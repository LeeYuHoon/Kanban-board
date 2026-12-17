"""Bounded, deterministic handoff and worktree evidence. Never calls a model."""
import hashlib
import json
import os
from pathlib import Path
import subprocess

MAX_FILES = 2000
MAX_BYTES = 32 * 1024 * 1024


def capture(workspace, exclude=()):
    """Hash tracked and nonignored files, including deletions; never follow symlinks. `exclude` names top folders."""
    root = Path(workspace).resolve(strict=True)
    proc = subprocess.run(['git','-C',str(root),'ls-files','-z','--cached','--others','--exclude-standard'],capture_output=True,timeout=15,check=True)
    names = sorted(name for name in set(os.fsdecode(p) for p in proc.stdout.split(b'\0') if p) if name.split('/')[0] not in exclude)
    if len(names) > MAX_FILES:
        raise ValueError('작업본 파일이 2,000개를 넘습니다. 작은 프로젝트로 나누세요.')
    records, total = {}, 0
    for name in names:
        path = root / name
        if '.git' in Path(name).parts or not path.resolve().is_relative_to(root):
            raise ValueError('작업본 밖을 가리키는 파일은 지원하지 않습니다.')
        if any(p.is_symlink() for p in (path, *list(path.parents)[:len(Path(name).parts)-1])):
            raise ValueError('심볼릭 링크가 있는 작업본은 자동 반영할 수 없습니다.')
        if not path.exists():
            records[name] = None
            continue
        if not path.is_file():
            raise ValueError('서브모듈·특수 파일은 자동 반영할 수 없습니다.')
        size = path.stat().st_size
        total += size
        if total > MAX_BYTES:
            raise ValueError('작업본 검증 대상이 32MB를 넘습니다.')
        with path.open('rb') as stream:content = stream.read(size+1)
        if len(content) != size:
            raise ValueError('검증 중 파일이 변경되었습니다. 다시 확인하세요.')
        records[name] = {'sha256':hashlib.sha256(content).hexdigest(),'executable':bool(path.stat().st_mode & 0o111)}
    digest = hashlib.sha256(json.dumps(records,sort_keys=True).encode()).hexdigest()
    return {'digest':digest,'files':records}


TEST_SETTINGS = ('pytest.ini','tox.ini','pyproject.toml','package.json','Makefile','Cargo.toml','go.mod')


def protected_tests(snapshot):
    def protected(name):
        p=Path(name)
        return (any(x in ('tests','test','__tests__') for x in p.parts) or
                p.name.startswith('test_') or '.test.' in p.name or '.spec.' in p.name or
                p.name in TEST_SETTINGS)
    return {k:v for k,v in snapshot['files'].items() if protected(k)}


RULE_NAMES = ('commons.md', 'AGENTS.md', 'AGENTS.override.md', 'CLAUDE.md', 'CLAUDE.local.md')
RULE_FOLDERS = ('.claude', '.codex')


def protected_rules(snapshot, sources=()):
    """Instruction files a code step may not touch, at any depth.

    Covers what Claude Code and Codex read as standing instructions (AGENTS.md / CLAUDE.md in any
    folder, everything under .claude/ and .codex/), commons.md, and every source document of the
    pinned rules. The result holds only files that exist, so comparing two results also catches a
    file that was created or deleted. Files ignored by Git are outside the snapshot and are never
    part of the change that can be applied.
    """
    listed = {source['path'] for source in sources if isinstance(source, dict) and source.get('path')}

    def rule(name):
        parts = Path(name).parts
        return name in listed or parts[-1] in RULE_NAMES or any(part in RULE_FOLDERS for part in parts[:-1])
    return {name: value for name, value in snapshot['files'].items() if value is not None and rule(name)}


def answers(store, run_id, limit=48000, final_only=False):
    """Keep final text only. Mark truncation; full original output stays in the DB."""
    text, pending = '', ''
    with store.connect() as db:
        for row in db.execute("SELECT text FROM workspace_run_output WHERE run_id=? AND channel='stdout' ORDER BY seq",(run_id,)):
            pending += row['text']
            while '\n' in pending:
                line, pending = pending.split('\n',1)
                try: value=json.loads(line)
                except ValueError: continue
                item=value.get('item',{})
                if value.get('type')=='item.completed' and item.get('type')=='agent_message':text=('' if final_only else text)+item.get('text','')+'\n'
                if value.get('type')=='assistant':
                    chunk='\n'.join(x.get('text','') for x in value.get('message',{}).get('content',[]) if x.get('type')=='text')
                    if chunk.strip():text=('' if final_only else text)+chunk+'\n'
                if value.get('type')=='result' and (not text.strip() or final_only) and isinstance(value.get('result'),str):text=('' if final_only else text)+value['result']+'\n'
                if len(text)>limit:text='[이전 답변 일부 생략 — 원본 출력에서 확인]\n'+text[-limit:]
    return text.strip()


def patch_bytes(run):
    root=Path(run['workspace']).resolve(strict=True)
    if run['mode']!='worktree' or not run['base_commit']:
        raise ValueError('별도 Git 작업본만 비교할 수 있습니다.')
    capture(root)  # rejects symlink escapes, oversized repos, submodules
    args=['git','-C',str(root),'diff','--no-ext-diff','--no-textconv','--no-renames','--binary',
          '--no-color','--src-prefix=a/','--dst-prefix=b/']  # the user's own diff settings must not change the patch
    result=subprocess.run(args+[run['base_commit'],'--'],capture_output=True,timeout=15,check=True).stdout
    names=subprocess.run(['git','-C',str(root),'ls-files','-z','--others','--exclude-standard'],capture_output=True,timeout=15,check=True).stdout
    for name in names.split(b'\0'):
        if not name:continue
        proc=subprocess.run(args+['--no-index','--','/dev/null',os.fsdecode(name)],capture_output=True,timeout=15)
        if proc.returncode not in (0,1):raise ValueError('새 파일 비교에 실패했습니다.')
        result+=proc.stdout
        if len(result)>8*1024*1024:raise ValueError('변경 내용이 8MB를 넘습니다. 작업 폴더에서 직접 확인하세요.')
    if len(result)>8*1024*1024:raise ValueError('변경 내용이 8MB를 넘습니다.')
    return result


def arrived(project, patch):
    """After an interrupted apply: 'applied', 'absent', or 'partial' when the original shows neither clearly."""
    def fits(*extra):
        return subprocess.run(['git','-C',str(project),'apply','--check',*extra,'-'],input=patch,capture_output=True,timeout=30).returncode==0
    if not patch:return 'partial'
    return 'applied' if fits('-R') else 'absent' if fits() else 'partial'


def settled(result, project, patch):
    """Check the user's answer about an interrupted apply against the original; returns the record to keep."""
    from .collaboration import Conflict
    if result not in ('applied','retry','cancelled'):raise ValueError('반영 상태를 선택하세요.')
    found=arrived(project,patch)
    if result=='applied' and found=='absent':raise Conflict('원본에 이 변경이 없습니다. 다시 반영하거나 반영하지 않고 종료하세요.')
    if result=='retry' and found!='absent':raise Conflict('원본에 이 변경이 이미 있거나 일부만 남아 있습니다. 원본을 확인해 되돌린 뒤 다시 시도하거나, 반영됨으로 표시하세요.')
    return dict(result=result,found=found)


def run_diff(store, identifier):
    from . import executions as runs, collaboration as c
    run=runs.detail(store,identifier)
    if run['status'] in runs.ACTIVE:raise c.Conflict('실행을 멈춘 뒤 변경 내용을 확인하세요.')
    before=capture(run['workspace'])
    patch=patch_bytes(run)
    if capture(run['workspace'])['digest']!=before['digest']:
        raise c.Conflict('비교 중 작업본이 바뀌었습니다. 다시 확인하세요.')
    return {'patch':patch.decode('utf-8','replace'),'digest':before['digest'],'workspace':run['workspace']}

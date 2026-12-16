"""Deterministic capability filtering and immutable, explainable task tool selection."""
import json
import time
from . import capabilities, tool_registry as registry, collaboration
from .store import now


def migrate(db):
    db.execute('''CREATE TABLE IF NOT EXISTS task_manifests(task_id TEXT PRIMARY KEY,
        document TEXT NOT NULL,created_at TEXT NOT NULL)''')


def get(store,task_id):
    with store.connect() as db:row=db.execute('SELECT document FROM task_manifests WHERE task_id=?',(task_id,)).fetchone()
    return json.loads(row[0]) if row else None


def preview(store,data):
    fields={'task_id','required','preference','combinations','allow_delegation','trial'}
    if set(data)-{'release_ids'}!=fields or data['preference'] not in ('quality','balanced','cost'):raise ValueError('도구 선택 요청을 확인하세요.')
    release_ids=data.get('release_ids')
    if release_ids is not None and (not isinstance(release_ids,list) or not release_ids or len(release_ids)>16 or any(not isinstance(value,str) for value in release_ids)):raise ValueError('시험할 고정 버전 목록을 확인하세요.')
    if type(data['allow_delegation']) is not bool or type(data['trial']) is not bool:raise ValueError('위임·시험 선택을 확인하세요.')
    task=collaboration.detail(store,data['task_id'])
    if task['archived']:raise ValueError('보관된 작업은 구성할 수 없습니다.')
    required=data['required'];combos=data['combinations']
    if not isinstance(required,list) or len(required)>16 or not isinstance(combos,dict) or set(combos)-set(collaboration.ROLES):raise ValueError('필수 기능·담당 조합을 확인하세요.')
    for role,combo in combos.items():
        capabilities.combination(combo)
        if combo['host']!=task['roles'][role]['tool'] or combo['model']!=(task['roles'][role]['model'] or 'default'):
            raise ValueError('저장한 역할·모델과 확인 조합이 다릅니다. 먼저 담당을 수정하세요.')
    choices=[];waiting=[];excluded=[];tools=registry.listing(store)
    for need in required:
        if not isinstance(need,dict) or set(need)!={'role','capability'} or need['role'] not in collaboration.ROLES or not isinstance(need['capability'],str) or not 1<=len(need['capability'])<=160:raise ValueError('역할별 필수 기능을 확인하세요.')
        candidates=[]
        for role,combo in combos.items():
            if role!=need['role'] and not data['allow_delegation']:continue
            for tool in tools:
                if release_ids is not None and tool['id'] not in release_ids:continue
                if need['capability'] not in tool['capabilities']:continue
                reason=None
                if not tool['enabled']:reason='설치되지 않은 버전'
                elif tool['kind'] not in ('skill','mcp','plugin'):reason='이 종류의 실행 전달부는 아직 지원하지 않습니다.'
                elif tool['kind']=='mcp' and (not {'project.read'}<=set(tool['permissions']) or set(tool['permissions'])-{'project.read','project.write'}):reason='MCP 실행은 작업본 읽기·쓰기 권한만 지원'
                elif combo['device']!='main':reason='원격 도구 전달 미지원'
                elif combo['host'] not in tool['hosts']:reason='호스트 미지원'
                elif not set(tool['permissions'])<=set(combo['permissions']):reason='필요 권한 미허용'
                elif combo['auth']=='missing':reason='인증 미설정'
                else:
                    checks=capabilities.status(store,tool['id'],combo)
                    if any(checks[stage]['status']!='passed' for stage in ('metadata','connection')):reason='메타데이터 또는 연결 확인 필요'
                    elif not data['trial'] and checks['task']['status']!='passed':reason='대표 과제 검증 필요'
                if reason:
                    excluded.append(dict(release_id=tool['id'],role=role,capability=need['capability'],reason=reason));continue
                registry.verify(store,tool)
                # Comparable metrics exist only when recorded by a completed evaluation.
                try:metrics=json.loads(checks['task'].get('evidence','{}')).get('metrics',{})
                except (ValueError,AttributeError):metrics={}
                quality=float(metrics.get('quality',0));seconds=float(metrics.get('seconds',1e9));cost=float(metrics.get('cost',1e9))
                rank=(-quality,seconds,cost) if data['preference']=='quality' else (cost,-quality,seconds) if data['preference']=='cost' else (-quality,seconds+cost)
                candidates.append((role!=need['role'],rank,tool['id'],role,combo,tool,checks))
        if not candidates:
            waiting.append(need);continue
        _,_,_,role,combo,tool,checks=min(candidates,key=lambda c:c[:3])
        choices.append(dict(requested_role=need['role'],role=role,capability=need['capability'],release_id=tool['id'],name=tool['name'],version=tool['version'],kind=tool['kind'],digest=tool['digest'],combination=combo,
            task_verified=checks['task']['status']=='passed',reason=('필수 기능을 지원하는 허용된 다른 담당에게 위임' if role!=need['role'] else '호환성·권한·검증 조건을 통과한 동등 도구 중 선택'),
            body=instruction_body(store,tool,need['capability'])))
    # Independently ranked capabilities can choose different versions of the
    # same named skill. Never inject those conflicting instructions together.
    versions={}
    for choice in choices:
        versions.setdefault((choice['role'],choice['name']),set()).add(choice['release_id'])
    conflicts={key for key,values in versions.items() if len(values)>1}
    retained=[]
    for choice in choices:
        if (choice['role'],choice['name']) in conflicts:
            need=dict(role=choice['requested_role'],capability=choice['capability'])
            if need not in waiting:waiting.append(need)
            excluded.append(dict(release_id=choice['release_id'],role=choice['role'],capability=choice['capability'],reason='같은 담당에게 동일 도구의 서로 다른 버전이 선택되었습니다. 필요한 기능을 함께 제공하는 한 버전만 설치하세요.'))
        else:retained.append(choice)
    unique={(choice['role'],choice['release_id']):choice for choice in retained}
    if len({c['digest'] for c in unique.values()})<len(unique):
        # Same instruction is loaded once per role; cross-role reuse is intentional.
        unique={(c['role'],c['digest']):c for c in unique.values()}
    if sum(len(c['body'].encode()) for c in unique.values())>256*1024:raise ValueError('선택한 스킬 본문이 256KiB를 넘었습니다.')
    return dict(task_id=task['id'],revision=task['revision'],required=required,preference=data['preference'],trial=data['trial'],
        selections=list(unique.values()),waiting=waiting,excluded=excluded,ready=not waiting,created_at=now(),
        completion='프로그램 검증과 독립 검수 통과 후 원본 반영 확인',request=data)


def configure(store,data):
    document=preview(store,data)
    if not document['ready']:raise ValueError('필수 기능이 준비되지 않았습니다. 도구 확인 또는 허용된 담당 위임이 필요합니다.')
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        if db.execute('SELECT 1 FROM workspace_runs WHERE task_id=? LIMIT 1',(data['task_id'],)).fetchone():raise collaboration.Conflict('시작한 작업의 도구 구성은 변경할 수 없습니다. 새 작업을 준비하세요.')
        task=db.execute('SELECT revision,archived FROM collaboration_tasks WHERE id=?',(data['task_id'],)).fetchone()
        if not task or task['revision']!=document['revision'] or task['archived']:raise collaboration.Conflict('작업이 변경되었습니다. 다시 확인하세요.')
        db.execute('INSERT INTO task_manifests VALUES (?,?,?) ON CONFLICT(task_id) DO UPDATE SET document=excluded.document,created_at=excluded.created_at',(data['task_id'],json.dumps(document,ensure_ascii=False),now()))
    return document


def for_run(db,task_id,role,assignment,first):
    row=db.execute('SELECT document FROM task_manifests WHERE task_id=?',(task_id,)).fetchone()
    if not row:return {}
    document=json.loads(row[0])
    return validate_document(db,document,task_id,role,assignment,first)
def validate_document(db,document,task_id,role,assignment,first):
    if not document['ready']:raise ValueError('필수 도구가 준비되지 않았습니다.')
    if first:
        task=db.execute('SELECT revision FROM collaboration_tasks WHERE id=?',(task_id,)).fetchone()
        if not task or task[0]!=document['revision']:raise ValueError('도구 구성 후 작업이 변경되었습니다. 실행 구성을 다시 저장하세요.')
    for item in document['selections']:
        if first:
            stages=('metadata','connection') if document['trial'] else ('metadata','connection','task')
            for stage in stages:
                check=db.execute('SELECT status,expires_at FROM tool_checks WHERE release_id=? AND combination=? AND stage=? ORDER BY checked_at DESC,rowid DESC LIMIT 1',(item['release_id'],capabilities.combination(item['combination']),stage)).fetchone()
                if not check or check['status']!='passed' or check['expires_at']<=time.time():raise ValueError('도구 검증이 만료되거나 변경되었습니다. 실행 전에 다시 확인하세요.')
        if item['role']!=role:continue
        combo=item['combination']
        if capabilities.host_version(combo['host'])!=combo['host_version']:raise ValueError('설치된 호스트 버전이 고정한 실행 구성과 다릅니다. 다시 검증하세요.')
        if combo['host']!=assignment['tool'] or combo['model']!=(assignment['model'] or 'default'):
            raise ValueError('담당 교체 조합이 고정된 도구 구성과 다릅니다. 이 도구로는 자동 이어가기를 지원하지 않습니다.')
        if first:
            active=db.execute('SELECT enabled FROM tool_installations WHERE release_id=?',(item['release_id'],)).fetchone()
            if not active or not active[0]:raise ValueError('선택한 도구 버전이 해제되었습니다. 새 작업 구성을 확인하세요.')
    return document


def prompt(document,role):
    selected=[item for item in document.get('selections',[]) if item['role']==role]
    if not selected:return ''
    return '\n선택된 작업 도구 지침 (공통 규칙과 실행 권한 안에서만 사용):\n'+'\n\n'.join(item['name']+' '+item['version']+'\n'+item['body'] for item in selected)+'\n'


def instruction_body(store,tool,capability):
    root=registry.verify(store,tool)
    if tool['kind']=='plugin':
        from .plugin_adapter import body
        return body(root,tool)
    if tool['kind']=='skill':return (root/'SKILL.md').read_text()
    return 'Use the explicitly connected MCP server for '+capability+'.'

def for_flow_run(db,flow_id,task_id,role,assignment):
    row=db.execute('SELECT document FROM workspace_flows WHERE id=? AND task_id=?',(flow_id,task_id)).fetchone()
    if not row:return None
    state=json.loads(row[0])
    if state['stage']=='preparation' or 'tool_manifest' not in state:return None
    document=state['tool_manifest']
    return validate_document(db,document,task_id,role,assignment,True)

"""Versioned local tool bundles. Installation never executes source instructions."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import tempfile
import uuid
from .store import now
from .collaboration import Conflict
from .policy_import import SECRET

KINDS = {'skill', 'script', 'mcp', 'plugin', 'source'}
HOSTS = {'claude', 'codex', 'ollama'}
MAX_BYTES = 4 * 1024 * 1024


def migrate(db):
    db.execute('''CREATE TABLE IF NOT EXISTS tool_releases(id TEXT PRIMARY KEY,name TEXT NOT NULL,
        version TEXT NOT NULL,digest TEXT NOT NULL,document TEXT NOT NULL,created_at TEXT NOT NULL,
        UNIQUE(name,version))''')
    db.execute('''CREATE TABLE IF NOT EXISTS tool_installations(release_id TEXT PRIMARY KEY,
        enabled INTEGER NOT NULL,installed_at TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS tool_checks(id TEXT PRIMARY KEY,release_id TEXT NOT NULL,
        combination TEXT NOT NULL,stage TEXT NOT NULL,status TEXT NOT NULL,evidence TEXT NOT NULL,
        checked_at REAL NOT NULL,expires_at REAL NOT NULL)''')


def normalize(data):
    fields={'name','version','kind','source','license','hosts','capabilities','permissions','dependencies','entrypoint'}
    if set(data)!=fields: raise ValueError('도구 메타데이터 필드를 확인하세요.')
    for key in ('name','version','source','license'):
        if not isinstance(data[key],str) or not data[key].strip() or len(data[key])>500: raise ValueError('도구 '+key+' 값을 확인하세요.')
    if not re.fullmatch(r'[a-zA-Z0-9_.-]{1,80}',data['name']): raise ValueError('도구 이름은 영문·숫자·점·하이픈을 사용하세요.')
    if data['kind'] not in KINDS: raise ValueError('도구 종류를 확인하세요.')
    for key in ('hosts','capabilities','permissions','dependencies'):
        values=data[key]
        if not isinstance(values,list) or len(values)>30 or any(not isinstance(v,str) or not 1<=len(v)<=160 for v in values): raise ValueError('도구 '+key+' 목록을 확인하세요.')
    if not set(data['hosts'])<=HOSTS or not data['hosts']: raise ValueError('지원 호스트를 선택하세요.')
    if data['kind']=='plugin' and data['hosts']!=['claude']: raise ValueError('호스트 전용 플러그인은 Claude 전용으로 등록하세요.')
    entry=data['entrypoint']
    if not isinstance(entry,list) or len(entry)>20 or any(not isinstance(v,str) or len(v)>500 for v in entry): raise ValueError('진입점 인수를 확인하세요.')
    # Capabilities describe requirements; they are not proof of support.
    return {key:data[key] for key in sorted(fields)}


def collect(directory):
    root=Path(directory).resolve(strict=True)
    if not root.is_dir() or root in (Path('/'),Path.home()): raise ValueError('도구 폴더를 확인하세요.')
    files={};total=0
    scanned=0
    for directory,dirs,names in os.walk(root,followlinks=False):
        for name in dirs+names:
            if (Path(directory)/name).is_symlink(): raise ValueError('심볼릭 링크가 있는 도구는 등록할 수 없습니다.')
        dirs[:]=sorted(d for d in dirs if d not in ('.git','node_modules','__pycache__','.venv'))
        scanned+=len(dirs)+len(names)
        if scanned>1000: raise ValueError('도구 폴더의 항목이 너무 많습니다.')
        for name in sorted(names):
            if name=='.git':continue
            path=Path(directory)/name;relative=path.relative_to(root).as_posix()
            if SECRET.search(relative): raise ValueError('시크릿으로 보이는 파일을 제외한 별도 도구 폴더를 사용하세요.')
            if not path.is_file(): raise ValueError('일반 파일만 등록할 수 있습니다.')
            if len(files)>=200 or path.stat().st_size+total>MAX_BYTES: raise ValueError('도구는 200파일·4MiB 이하로 등록하세요.')
            content=path.read_bytes();total+=len(content)
            if total>MAX_BYTES: raise ValueError('도구 크기 한도를 넘었습니다.')
            files[relative]=content
    if not files: raise ValueError('도구 폴더에 파일이 없습니다.')
    return files


def bundle_digest(metadata,files):
    manifest={name:hashlib.sha256(body).hexdigest() for name,body in files.items()}
    digest=hashlib.sha256(json.dumps({'metadata':metadata,'files':manifest},sort_keys=True).encode()).hexdigest()
    return digest,manifest


def release(store,identifier):
    with store.connect() as db: row=db.execute('SELECT document FROM tool_releases WHERE id=?',(identifier,)).fetchone()
    if not row: raise ValueError('도구 버전을 찾을 수 없습니다.')
    return json.loads(row[0])


def register(store,data):
    if set(data)!={'directory','metadata'} or not isinstance(data['directory'],str): raise ValueError('도구 폴더와 메타데이터가 필요합니다.')
    metadata=normalize(data['metadata']);files=collect(data['directory']);digest,manifest=bundle_digest(metadata,files)
    if metadata['kind']=='skill' and 'SKILL.md' not in files: raise ValueError('문서형 스킬에는 SKILL.md가 필요합니다.')
    identifier=uuid.uuid4().hex
    document=dict(id=identifier,**metadata,digest=digest,files=manifest)
    destination=store.path.resolve().parent/'tools'/'releases'/identifier
    destination.parent.mkdir(parents=True,exist_ok=True)
    temporary=Path(tempfile.mkdtemp(prefix='tool-',dir=destination.parent))
    try:
        for name,content in files.items():
            target=temporary/name;target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(content)
        with store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            prior=db.execute('SELECT id,digest FROM tool_releases WHERE name=? AND version=?',(metadata['name'],metadata['version'])).fetchone()
            if prior:
                if prior['digest']!=digest: raise Conflict('같은 버전의 내용이 다릅니다. 새 버전으로 등록하세요.')
                return release(store,prior['id'])
            temporary.rename(destination)
            db.execute('INSERT INTO tool_releases VALUES (?,?,?,?,?,?)',(identifier,metadata['name'],metadata['version'],digest,json.dumps(document,ensure_ascii=False),now()))
    finally:
        if temporary.exists():shutil.rmtree(temporary)
    return document


def verify(store,document):
    root=store.path.resolve().parent/'tools'/'releases'/document['id']
    files=collect(root)
    metadata={k:v for k,v in document.items() if k not in ('id','digest','files','enabled')}
    digest,manifest=bundle_digest(metadata,files)
    if digest!=document['digest'] or manifest!=document['files']: raise ValueError('저장된 도구의 해시가 변경되었습니다. 실행하지 않습니다.')
    return root


def install(store,identifier,enabled):
    if type(enabled) is not bool: raise ValueError('활성 상태를 확인하세요.')
    document=release(store,identifier)
    if enabled:
        root=verify(store,document)
        if document['kind']=='plugin':
            from .plugin_adapter import body
            body(root,document)
        if document['kind']=='source': raise ValueError('호스트 플러그인과 일반 코드는 자동 설치하지 않습니다. 별도 검토 작업이 필요합니다.')
        with store.connect() as db:
            active={row[0] for row in db.execute('SELECT release_id FROM tool_installations WHERE enabled=1')}
        if not set(document['dependencies'])<=active: raise ValueError('고정된 의존 도구 버전을 먼저 설치하세요.')
    with store.connect() as db:
        db.execute('INSERT INTO tool_installations VALUES (?,?,?) ON CONFLICT(release_id) DO UPDATE SET enabled=excluded.enabled,installed_at=excluded.installed_at',(identifier,int(enabled),now()))
    return dict(release_id=identifier,enabled=enabled)


def listing(store):
    with store.connect() as db:
        rows=db.execute('SELECT r.document,COALESCE(i.enabled,0) enabled FROM tool_releases r LEFT JOIN tool_installations i ON i.release_id=r.id ORDER BY r.created_at DESC').fetchall()
    return [dict(json.loads(row['document']),enabled=bool(row['enabled'])) for row in rows]

"""Approved project rules and immutable task snapshots, independent of collected records."""
import difflib
import json
from pathlib import Path
import uuid
from . import policy_import
from .collaboration import Conflict
from .store import now

HARD_POLICY = {'workspace_only': True, 'manual_apply': True, 'validation_network': False}
BLOCKING = {'missing', 'outside', 'cycle', 'symlink', 'limit', 'encoding'}


def migrate(db):
    db.execute('''CREATE TABLE IF NOT EXISTS policy_drafts(id TEXT PRIMARY KEY,board_id TEXT NOT NULL,
        base_version INTEGER NOT NULL,document TEXT NOT NULL,created_at TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS project_policies(board_id TEXT NOT NULL,version INTEGER NOT NULL,
        document TEXT NOT NULL,created_at TEXT NOT NULL,PRIMARY KEY(board_id,version))''')
    db.execute('''CREATE TABLE IF NOT EXISTS task_policies(task_id TEXT PRIMARY KEY,
        document TEXT NOT NULL,created_at TEXT NOT NULL)''')


def project_root(store, board_id):
    with store.connect() as db:
        board = db.execute('SELECT directory,device_id FROM boards WHERE id=?', (board_id,)).fetchone()
    if not board or board['device_id']:
        raise ValueError('규칙 가져오기는 Main 프로젝트에서 지원합니다. 원격 프로젝트는 아직 지원하지 않습니다.')
    root = Path(board['directory']).resolve(strict=True)
    if not root.is_dir() or root in (Path('/'), Path.home()): raise ValueError('프로젝트 폴더를 확인하세요.')
    return root


def current(store, board_id):
    with store.connect() as db:
        row = db.execute('SELECT document FROM project_policies WHERE board_id=? ORDER BY version DESC LIMIT 1', (board_id,)).fetchone()
    return json.loads(row[0]) if row else None


def preview(store, board_id):
    root = project_root(store, board_id)
    found = policy_import.discover(root)
    previous = current(store, board_id)
    # Personal host rules are ignored by the executor, but their presence is disclosed.
    personal = [str(p) for p in (Path.home()/'.claude/CLAUDE.md', Path.home()/'.codex/AGENTS.md') if p.is_file()]
    if personal:
        found['issues'].append(dict(kind='personal', path=' / '.join(personal), message='개인 호스트 규칙이 존재합니다. 본문은 수집하지 않으며 실행기의 개인 설정 격리 옵션을 유지합니다.'))
    found.update(id=uuid.uuid4().hex, board_id=board_id, base_version=previous['version'] if previous else 0,
                 hard_policy=HARD_POLICY.copy(), diff=''.join(difflib.unified_diff(
                     (previous or {}).get('body', '').splitlines(True), found['body'].splitlines(True),
                     fromfile='승인된 commons.md', tofile='통합 초안 commons.md')))
    with store.connect() as db:
        db.execute('INSERT INTO policy_drafts VALUES (?,?,?,?,?)',
                   (found['id'], board_id, found['base_version'], json.dumps(found, ensure_ascii=False), now()))
    return found


def _waiting(db, board_id):
    return (not db.execute('SELECT 1 FROM project_policies WHERE board_id=? LIMIT 1', (board_id,)).fetchone()
            and db.execute('SELECT 1 FROM policy_drafts WHERE board_id=? LIMIT 1', (board_id,)).fetchone() is not None)


def pending(store, board_id):
    """True while an imported draft holds back new tasks: no rules are approved yet, and the user has not decided."""
    with store.connect() as db:
        return _waiting(db, board_id)


def discard(store, board_id):
    """The user decides not to use the imported draft. Approved versions and the source documents stay."""
    with store.connect() as db:
        db.execute('DELETE FROM policy_drafts WHERE board_id=?', (board_id,))
    return {'policy': current(store, board_id), 'pending_draft': False}


def approve(store, data):
    if set(data) != {'draft_id', 'body', 'acknowledged'} or data['acknowledged'] is not True:
        raise ValueError('초안과 충돌 검토 확인이 필요합니다.')
    body = data['body']
    if not isinstance(body, str) or not body.strip() or len(body.encode()) > policy_import.MAX_BYTES:
        raise ValueError('공통 규칙은 비어 있지 않은 256KiB 이하 본문이어야 합니다.')
    with store.connect() as db:
        row = db.execute('SELECT document FROM policy_drafts WHERE id=?', (data['draft_id'],)).fetchone()
    if not row: raise ValueError('규칙 초안을 찾을 수 없습니다.')
    draft = json.loads(row[0])
    latest_sources = policy_import.discover(project_root(store, draft['board_id']))
    if latest_sources['sources'] != draft['sources'] or latest_sources['issues'] != [i for i in draft['issues'] if i['kind'] != 'personal']:
        raise Conflict('규칙 원본이 변경되었습니다. 다시 가져와 검토하세요.')
    if any(i['kind'] in BLOCKING for i in draft['issues']):
        raise ValueError('누락·순환·범위 오류를 먼저 해결하고 다시 가져오세요.')
    version = draft['base_version'] + 1
    document = dict(board_id=draft['board_id'], version=version, body=body,
                    sha256=policy_import.digest(body), hard_policy=HARD_POLICY.copy(),
                    sources=[{k:s[k] for k in ('path','sha256')} for s in draft['sources']],
                    resolution='사용자 통합 초안 승인', approved_at=now())
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        latest = db.execute('SELECT MAX(version) FROM project_policies WHERE board_id=?', (draft['board_id'],)).fetchone()[0] or 0
        if latest != draft['base_version']: raise Conflict('다른 규칙 버전이 승인되었습니다. 다시 가져오세요.')
        db.execute('INSERT INTO project_policies VALUES (?,?,?,?)',
                   (draft['board_id'], version, json.dumps(document, ensure_ascii=False), now()))
    return document


def pin(db, task_id, board_id):
    row = db.execute('SELECT document FROM task_policies WHERE task_id=?', (task_id,)).fetchone()
    if row: return json.loads(row[0])
    row = db.execute('SELECT document FROM project_policies WHERE board_id=? ORDER BY version DESC LIMIT 1', (board_id,)).fetchone()
    if _waiting(db, board_id):
        raise ValueError('가져온 공통 규칙 초안이 있습니다. 프로젝트 규칙에서 승인하거나 버린 뒤 실행하세요.')
    document = json.loads(row[0]) if row else dict(board_id=board_id, version=0, body='',
        sha256=policy_import.digest(''), sources=[], hard_policy=HARD_POLICY.copy())
    db.execute('INSERT INTO task_policies VALUES (?,?,?)', (task_id, json.dumps(document, ensure_ascii=False), now()))
    return document


def snapshot(store, task_id):
    with store.connect() as db:
        row = db.execute('SELECT document FROM task_policies WHERE task_id=?', (task_id,)).fetchone()
    return json.loads(row[0]) if row else None


def prompt(document):
    if not document or not document.get('body'): return ''
    if policy_import.digest(document['body']) != document['sha256']: raise ValueError('공통 규칙 해시가 일치하지 않습니다.')
    return '\n\n프로젝트 승인 공통 규칙 v'+str(document['version'])+' · SHA256 '+document['sha256']+'\n'+document['body']+'\n\n'

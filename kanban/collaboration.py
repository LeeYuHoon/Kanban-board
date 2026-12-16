"""Persistent collaboration preparation; intentionally no process execution."""
import copy
import json
import re

from .store import now

ROLES = ('plan', 'code', 'test', 'review')
TOOLS = ('claude', 'codex', 'ollama')
DEFAULT_ROLES = {role: {'tool': tool, 'model': '', 'effort': 'medium'} for role, tool in
                 zip(ROLES, ('claude', 'codex', 'codex', 'claude'))}


class Conflict(ValueError):
    pass


def migrate(db):
    # Additive tables: collected cards and remote replication are independent.
    db.execute('''CREATE TABLE IF NOT EXISTS collaboration_defaults (
        id INTEGER PRIMARY KEY CHECK(id=1), roles TEXT NOT NULL,
        revision INTEGER NOT NULL, updated_at TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS collaboration_tasks (
        id TEXT PRIMARY KEY, board_id TEXT NOT NULL REFERENCES boards(id),
        title TEXT NOT NULL, goal TEXT NOT NULL, roles TEXT NOT NULL,
        status TEXT NOT NULL CHECK(status='draft'), archived INTEGER NOT NULL DEFAULT 0,
        revision INTEGER NOT NULL, created_at TEXT NOT NULL, updated_at TEXT NOT NULL,
        creation_payload TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS collaboration_events (
        seq INTEGER PRIMARY KEY, task_id TEXT NOT NULL REFERENCES collaboration_tasks(id),
        kind TEXT NOT NULL, created_at TEXT NOT NULL, revision INTEGER NOT NULL)''')
    db.execute('CREATE INDEX IF NOT EXISTS collaboration_events_task ON collaboration_events(task_id,seq)')
    db.execute('CREATE INDEX IF NOT EXISTS collaboration_tasks_list ON collaboration_tasks(archived,created_at DESC,id)')


def text(value, label, maximum):
    if not isinstance(value, str) or not value.strip() or len(value) > maximum or '\x00' in value:
        raise ValueError(f'{label}: 1~{maximum}자로 입력하세요.')
    return value.strip()


def roles(value):
    if not isinstance(value, dict) or set(value) != set(ROLES):
        raise ValueError('설계·구현·테스트·검수 담당을 모두 선택하세요.')
    result = {}
    for role in ROLES:
        item = value[role]
        extra = item.get('additional', []) if isinstance(item, dict) else []
        if not isinstance(extra, list) or len(extra)>3 or (extra and role not in ('test','review')):
            raise ValueError('테스트·검수 담당은 각각 1~4명으로 지정하세요.')
        if isinstance(item, dict):item={k:v for k,v in item.items() if k!='additional'}
        if not isinstance(item, dict) or set(item) not in ({'tool', 'model'}, {'tool', 'model', 'effort'}):
            raise ValueError('도구·모델·추론 노력을 지정하세요.')
        if not isinstance(item['tool'], str) or item['tool'] not in TOOLS:
            raise ValueError('지원하지 않는 AI 도구입니다.')
        model = item['model']
        if not isinstance(model, str) or len(model) > 160 or any(ord(c) < 32 for c in model):
            raise ValueError('모델 이름은 줄바꿈 없이 160자 이내로 입력하세요.')
        from .model_catalog import EFFORT_LABELS
        effort = item.get('effort', 'medium')
        if not isinstance(effort, str) or effort not in EFFORT_LABELS:
            raise ValueError('지원하지 않는 추론 노력입니다.')
        result[role] = {'tool': item['tool'], 'model': model.strip(), 'effort': effort}
        if extra:
            normalized=[]
            for member in extra:
                if not isinstance(member,dict) or 'additional' in member:raise ValueError('추가 담당 구성을 확인하세요.')
                normalized.append(roles({r:member for r in ROLES})['plan'])
            result[role]['additional']=normalized
    return result


def members(assignment):
    return [{k:v for k,v in assignment.items() if k!='additional'}, *assignment.get('additional', [])]


def revision(value):
    if type(value) is not int or value < 0:
        raise ValueError('저장 버전이 올바르지 않습니다. 새로고침하세요.')
    return value


def identifier(value):
    if not isinstance(value, str) or not re.fullmatch('[0-9a-f]{32}', value):
        raise ValueError('협업 ID가 올바르지 않습니다.')
    return value


def defaults(store):
    with store.connect() as db:
        row = db.execute('SELECT * FROM collaboration_defaults WHERE id=1').fetchone()
    return {'roles': roles(json.loads(row['roles'])), 'revision': row['revision']} if row else {
        'roles': copy.deepcopy(DEFAULT_ROLES), 'revision': 0}


def save_defaults(store, data):
    if set(data) != {'roles', 'revision'}:
        raise ValueError('기본 담당 저장 요청이 올바르지 않습니다.')
    assigned, version = roles(data['roles']), revision(data['revision'])
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT revision FROM collaboration_defaults WHERE id=1').fetchone()
        if version != (row['revision'] if row else 0):
            raise Conflict('다른 창에서 기본값을 변경했습니다. 최신 값을 불러온 뒤 다시 저장하세요.')
        db.execute('INSERT OR REPLACE INTO collaboration_defaults VALUES (1,?,?,?)',
                   (json.dumps(assigned), version + 1, now()))
    return {'roles': assigned, 'revision': version + 1}


def decode(row):
    item = dict(row)
    item.pop('creation_payload', None)
    item['roles'] = roles(json.loads(item['roles']))
    item['archived'] = bool(item['archived'])
    return item


def detail(store, task_id):
    identifier(task_id)
    with store.connect() as db:
        row = db.execute('SELECT * FROM collaboration_tasks WHERE id=?', (task_id,)).fetchone()
        if row is None:
            raise ValueError('협업을 찾을 수 없습니다.')
        item = decode(row)
        item['events'] = [dict(e) for e in db.execute(
            'SELECT kind,created_at,revision FROM collaboration_events WHERE task_id=? ORDER BY seq DESC LIMIT 50',
            (task_id,))]
    return item


def changed_since(db, task_id, since):
    """Whether a direct run that may edit started after `since`: its result is not in the original yet."""
    return db.execute("SELECT 1 FROM workspace_runs WHERE task_id=? AND flow_id IS NULL AND mode='worktree' AND write_allowed=1 AND created_at>? LIMIT 1",
                      (task_id, since or '')).fetchone() is not None


def attach_status(db, item):
    """Latest run and flow state of one task. A finished flow yields to a newer direct run, except that an
    applied change stays applied when the user only asked a question about it afterwards."""
    run=db.execute('SELECT status,flow_id FROM workspace_runs WHERE task_id=? ORDER BY created_at DESC LIMIT 1',(item['id'],)).fetchone()
    item['run_status']=run['status'] if run else None
    flow=db.execute('SELECT id,status,updated_at,document FROM workspace_flows WHERE task_id=? ORDER BY updated_at DESC LIMIT 1',(item['id'],)).fetchone()
    remote=db.execute('SELECT document FROM workspace_remote_flows WHERE task_id=? ORDER BY rowid DESC LIMIT 1',(item['id'],)).fetchone()
    current=json.loads(remote['document']) if remote else json.loads(flow['document']) if flow else None
    item['flow_status']=current['status'] if remote else flow['status'] if flow else None
    item['flow_stage']=current.get('stage') if current else None
    if current and item['flow_status'] in ('applied','cancelled','failed') and run and run['flow_id']!=current['id']:
        if item['flow_status']=='applied' and run['status'] not in ('preparing','running','stopping'):
            last=db.execute('SELECT MAX(created_at) FROM workspace_runs WHERE task_id=? AND flow_id=?',(item['id'],current['id'])).fetchone()[0]
            if not changed_since(db,item['id'],last):return item
        item['flow_status']=item['flow_stage']=None
    return item


def listing(store, archived=False, offset=0):
    if type(offset) is not int or not 0 <= offset <= 1000000:
        raise ValueError('목록 위치가 올바르지 않습니다.')
    with store.connect() as db:
        total = db.execute('SELECT COUNT(*) FROM collaboration_tasks WHERE archived=?', (int(archived),)).fetchone()[0]
        items = [decode(row) for row in db.execute('''SELECT id,board_id,title,roles,status,archived,
            revision,created_at,updated_at FROM collaboration_tasks WHERE archived=?
            ORDER BY created_at DESC,id DESC LIMIT 50 OFFSET ?''', (int(archived), offset))]
        for item in items:
            attach_status(db, item)
    return {'tasks': items, 'total': total, 'next_offset': offset + len(items) if offset + len(items) < total else None}


def create(store, data, goal_limit=10000):
    """`goal_limit` is larger for sub-tasks, whose goal also carries the file scope and repair feedback."""
    if set(data) != {'id', 'board_id', 'title', 'goal', 'roles'}:
        raise ValueError('협업 생성 요청이 올바르지 않습니다.')
    task_id = identifier(data['id'])
    board_id = text(data['board_id'], '프로젝트', 128)
    title, goal = text(data['title'], '작업 이름', 120), text(data['goal'], '목표', goal_limit)
    assigned = roles(data['roles'])
    payload = json.dumps(dict(board_id=board_id, title=title, goal=goal, roles=assigned), sort_keys=True)
    stamp = now()
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        previous = db.execute('SELECT creation_payload FROM collaboration_tasks WHERE id=?', (task_id,)).fetchone()
        if previous:
            original = json.loads(previous['creation_payload'])
            original['roles'] = roles(original['roles'])
            if json.dumps(original, sort_keys=True) != payload:
                raise Conflict('같은 요청 ID에 다른 내용이 있습니다. 새 협업으로 저장하세요.')
        else:
            board = db.execute('SELECT device_id,directory FROM boards WHERE id=?', (board_id,)).fetchone()
            if board is None or (board['device_id'] and not db.execute('SELECT 1 FROM remote_devices WHERE id=? AND enabled=1',(board['device_id'],)).fetchone()):
                raise ValueError('Main 또는 연결된 원격 프로젝트를 선택하세요.')
            db.execute('''INSERT INTO collaboration_tasks
                (id,board_id,title,goal,roles,status,revision,created_at,updated_at,creation_payload)
                VALUES (?,?,?,?,?,'draft',1,?,?,?)''',
                (task_id, board_id, title, goal, json.dumps(assigned), stamp, stamp, payload))
            db.execute('INSERT INTO collaboration_events(task_id,kind,created_at,revision) VALUES (?,?,?,1)',
                       (task_id, 'created', stamp))
    return detail(store, task_id)


def update(store, task_id, data):
    identifier(task_id)
    if set(data) not in ({'revision', 'title', 'goal', 'roles'}, {'revision', 'archived'}):
        raise ValueError('협업 수정 요청이 올바르지 않습니다.')
    version = revision(data['revision'])
    archive = 'archived' in data
    if archive:
        if type(data['archived']) is not bool:
            raise ValueError('보관 여부가 올바르지 않습니다.')
    else:
        title, goal = text(data['title'], '작업 이름', 120), text(data['goal'], '목표', 10000)
        assigned = roles(data['roles'])
    stamp = now()
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        row = db.execute('SELECT revision,archived,status FROM collaboration_tasks WHERE id=?', (task_id,)).fetchone()
        if row is None:
            raise ValueError('협업을 찾을 수 없습니다.')
        if db.execute("SELECT 1 FROM workspace_runs WHERE task_id=? AND status IN ('preparing','running','stopping')", (task_id,)).fetchone():
            raise Conflict('AI 실행을 중단한 뒤 목표·담당을 수정하거나 보관하세요.')
        if db.execute("SELECT 1 FROM workspace_flows WHERE task_id=? AND status NOT IN ('cancelled','applied','failed')",(task_id,)).fetchone():
            raise Conflict('자동 협업을 종료한 뒤 목표·담당을 수정하세요.')
        graph_rows=db.execute('SELECT document FROM task_graphs WHERE task_id=?',(task_id,)).fetchall()
        if any(json.loads(graph[0])['status'] not in ('applied','cancelled') for graph in graph_rows):raise Conflict('분업 계획을 종료한 뒤 목표·담당을 수정하세요.')
        remote_flows=db.execute('SELECT document FROM workspace_remote_flows WHERE task_id=?',(task_id,)).fetchall()
        if any(json.loads(f['document']).get('status') not in ('cancelled','applied','failed') for f in remote_flows):
            raise Conflict('원격 자동 협업을 종료한 뒤 수정하세요.')
        if row['revision'] != version:
            raise Conflict('다른 창에서 협업을 변경했습니다. 최신 내용을 불러온 뒤 다시 저장하세요.')
        if not archive and (row['archived'] or row['status'] != 'draft'):
            raise ValueError('실행 준비 상태의 협업만 수정할 수 있습니다.')
        if archive:
            db.execute('UPDATE collaboration_tasks SET archived=?,revision=revision+1,updated_at=? WHERE id=?',
                       (int(data['archived']), stamp, task_id))
            kind = 'archived' if data['archived'] else 'restored'
        else:
            db.execute('UPDATE collaboration_tasks SET title=?,goal=?,roles=?,revision=revision+1,updated_at=? WHERE id=?',
                       (title, goal, json.dumps(assigned), stamp, task_id))
            kind = 'edited'
        db.execute('INSERT INTO collaboration_events(task_id,kind,created_at,revision) VALUES (?,?,?,?)',
                   (task_id, kind, stamp, version + 1))
    return detail(store, task_id)

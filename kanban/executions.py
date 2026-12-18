"""Bounded execution slots, immutable attempts, reusable worktrees and durable output."""
import fcntl
import json
import os
import signal
import subprocess
import sys
import threading
from pathlib import Path

from . import collaboration
from .model_transport import executable, MetadataError
from .store import now

ACTIVE = ('preparing', 'running', 'stopping')


def migrate(db):
    db.execute('''CREATE TABLE IF NOT EXISTS workspace_runs (
        id TEXT PRIMARY KEY, task_id TEXT NOT NULL REFERENCES collaboration_tasks(id),
        role TEXT NOT NULL, tool TEXT NOT NULL, model TEXT NOT NULL, effort TEXT NOT NULL,
        goal TEXT NOT NULL, project TEXT NOT NULL, workspace TEXT NOT NULL DEFAULT '',
        mode TEXT NOT NULL, base_commit TEXT, status TEXT NOT NULL,
        created_at TEXT NOT NULL, finished_at TEXT, exit_code INTEGER, error TEXT,
        session_id TEXT, request_payload TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS workspace_run_output (
        seq INTEGER PRIMARY KEY, run_id TEXT NOT NULL REFERENCES workspace_runs(id),
        channel TEXT NOT NULL, text TEXT NOT NULL, created_at TEXT NOT NULL)''')
    columns = {r['name'] for r in db.execute('PRAGMA table_info(workspace_runs)')}
    for name, definition in {
        'parent_run': 'TEXT', 'workspace_key': "TEXT NOT NULL DEFAULT ''",
        'handoff': "TEXT NOT NULL DEFAULT ''", 'instruction': "TEXT NOT NULL DEFAULT ''", 'flow_id': 'TEXT',
        'write_allowed': 'INTEGER NOT NULL DEFAULT 1', 'failure_kind': 'TEXT',
        'reported_input': 'INTEGER', 'reported_output': 'INTEGER',
        'validation_args': "TEXT NOT NULL DEFAULT '[]'",
        'policy_snapshot': "TEXT NOT NULL DEFAULT '{}'",
        # What the worker actually handed to the CLI: rule version/hash, prompt hash, access mode.
        'delivery': "TEXT NOT NULL DEFAULT '{}'",
        'manifest_snapshot': "TEXT NOT NULL DEFAULT '{}'",
        'device_id': "TEXT NOT NULL DEFAULT ''", 'remote_cursor': 'INTEGER NOT NULL DEFAULT 0'
    }.items():
        if name not in columns: db.execute('ALTER TABLE workspace_runs ADD COLUMN '+name+' '+definition)
    db.execute('CREATE TABLE IF NOT EXISTS execution_remote_grants(device_id TEXT PRIMARY KEY,token TEXT NOT NULL)')
    db.execute('CREATE TABLE IF NOT EXISTS workspace_remote_flows(id TEXT PRIMARY KEY,task_id TEXT NOT NULL,device_id TEXT NOT NULL,document TEXT NOT NULL,request_payload TEXT NOT NULL)')
    remote_columns={row['name'] for row in db.execute('PRAGMA table_info(workspace_remote_flows)')}
    if 'status' not in remote_columns:
        db.execute("ALTER TABLE workspace_remote_flows ADD COLUMN status TEXT NOT NULL DEFAULT 'dispatching'")
        for row in list(db.execute('SELECT id,document FROM workspace_remote_flows')):
            db.execute('UPDATE workspace_remote_flows SET status=? WHERE id=?',(json.loads(row['document']).get('status','dispatching'),row['id']))
    db.execute('CREATE INDEX IF NOT EXISTS workspace_remote_flow_status ON workspace_remote_flows(status)')
    db.execute('CREATE INDEX IF NOT EXISTS workspace_remote_flow_task ON workspace_remote_flows(task_id)')
    db.execute('CREATE TABLE IF NOT EXISTS execution_remote_events(run_id TEXT NOT NULL,remote_seq INTEGER NOT NULL,PRIMARY KEY(run_id,remote_seq))')
    db.execute('CREATE INDEX IF NOT EXISTS workspace_run_status ON workspace_runs(status)')
    db.execute('CREATE INDEX IF NOT EXISTS workspace_run_flow ON workspace_runs(flow_id)')
    db.execute('CREATE INDEX IF NOT EXISTS workspace_run_task ON workspace_runs(task_id,created_at)')
    db.execute('CREATE INDEX IF NOT EXISTS workspace_output_cursor ON workspace_run_output(run_id,seq)')


def record_usage(store, run_id, usage):
    """Only terminal CLI events carry per-run totals. Missing counts are not zero."""
    if not isinstance(usage, dict):
        return
    values = (usage.get('input_tokens'), usage.get('output_tokens'))
    if not all(type(n) is int and 0 <= n < 10**12 for n in values):
        return
    with store.connect() as db:
        db.execute('UPDATE workspace_runs SET reported_input=?,reported_output=? WHERE id=?',
                   (*values, run_id))


def row_value(row):
    item = dict(row)
    item.pop('request_payload', None)
    return item


def detail(store, run_id):
    collaboration.identifier(run_id)
    with store.connect() as db:
        row = db.execute('SELECT * FROM workspace_runs WHERE id=?', (run_id,)).fetchone()
    if not row:
        raise ValueError('실행 기록을 찾을 수 없습니다.')
    return row_value(row)


def listing(store, task_id):
    collaboration.identifier(task_id)
    with store.connect() as db:
        return [row_value(r) for r in db.execute(
            'SELECT id,task_id,role,tool,model,effort,mode,workspace,status,created_at,finished_at,'
            'exit_code,error,base_commit,session_id,parent_run,flow_id,failure_kind,device_id,instruction FROM workspace_runs '
            'WHERE task_id=? ORDER BY created_at DESC LIMIT 50', (task_id,))]


def output(store, run_id, after=0):
    run = detail(store, run_id)
    if type(after) is not int or after < 0:
        raise ValueError('출력 위치가 올바르지 않습니다.')
    with store.connect() as db:
        rows = [dict(r) for r in db.execute('SELECT seq,channel,text,created_at FROM workspace_run_output '
                                          'WHERE run_id=? AND seq>? ORDER BY seq LIMIT 100', (run_id, after))]
    return {'run': run, 'events': rows, 'cursor': rows[-1]['seq'] if rows else after, 'more': len(rows) == 100}


def tail(store, run_id, limit=1500000):
    """The end of a run's standard output, from a line start. `output` pages from the beginning."""
    parts, size = [], 0
    with store.connect() as db:
        for row in db.execute("SELECT text FROM workspace_run_output WHERE run_id=? AND channel='stdout' ORDER BY seq DESC", (run_id,)):
            parts.append(row['text'])
            size += len(row['text'])
            if size >= limit:
                return ''.join(reversed(parts)).partition('\n')[2]
    return ''.join(reversed(parts))


def events(store, run_id):
    """Every JSON event of a run. A long line is stored in several rows (see `append`), so rows are joined first."""
    with store.connect() as db:
        rows = db.execute("SELECT text FROM workspace_run_output WHERE run_id=? AND channel='stdout' ORDER BY seq", (run_id,)).fetchall()
    for line in ''.join(row['text'] for row in rows).split('\n'):
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if isinstance(value, dict):
            yield value


def append(store, run_id, channel, text):
    # Chunk rather than truncate: all received output remains retrievable.
    with store.connect() as db:
        for start in range(0, len(text), 16000):
            db.execute('INSERT INTO workspace_run_output(run_id,channel,text,created_at) VALUES (?,?,?,?)',
                       (run_id, channel, text[start:start+16000], now()))


def finish(store, run_id, status, code=None, error=None):
    with store.connect() as db:
        db.execute('UPDATE workspace_runs SET status=?,exit_code=?,error=?,finished_at=? WHERE id=?',
                   (status, code, error, now(), run_id))


def git(project, *args, timeout=15):
    result = subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', '-C', str(project), *args],
                            stdout=subprocess.PIPE, stderr=subprocess.PIPE, timeout=timeout)
    if result.returncode:
        raise ValueError('Git 작업본을 준비하지 못했습니다. 저장소 상태를 확인하세요.')
    return result.stdout.decode('utf-8', 'replace').strip()


class Manager:
    def __init__(self, store, catalog, worker_command=None):
        self.store, self.catalog = store, catalog
        self.root = store.path.resolve().parent / 'workspaces'
        self.root.mkdir(parents=True, exist_ok=True)
        self.lock = threading.Lock()
        self.children = {}
        self.worker_command = worker_command or [sys.executable, '-m', 'kanban.execution_worker']
        self.closed = False
        from .terminals import Manager as TerminalManager
        self.terminals = TerminalManager(store)
        # Recover only when every inherited process slot is free. A crashed
        # server's worker keeps its slot until its children have stopped.
        fds=[self._file_lock('execution-'+str(i)+'.lock') for i in range(8)]
        if all(fd is not None for fd in fds):
            with store.connect() as db:
                db.execute("UPDATE workspace_runs SET status='interrupted',finished_at=?,error=? "
                           "WHERE device_id='' AND status IN ('preparing','running','stopping')",
                           (now(), '이전 서버가 종료되었습니다. 자동으로 다시 실행하지 않습니다.'))
        for fd in fds:
            if fd is not None:os.close(fd)

    def _file_lock(self, name, shared=False):
        fd=os.open(self.store.path.parent/name,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW,0o600)
        try:
            fcntl.flock(fd,(fcntl.LOCK_SH if shared else fcntl.LOCK_EX)|fcntl.LOCK_NB)
            return fd
        except BlockingIOError:
            os.close(fd)
            return None

    def capacity(self):
        value=self.store.setting('execution_parallelism','1')
        try:return max(1,min(8,int(value)))
        except (ValueError,TypeError):return 1

    def configure(self, data):
        if set(data)!={'parallelism'} or type(data['parallelism']) is not int or not 1<=data['parallelism']<=8:
            raise ValueError('동시 실행 수는 1~8로 지정하세요.')
        with self.lock:
            with self.store.connect() as db:
                if db.execute("SELECT 1 FROM workspace_runs WHERE device_id='' AND status IN ('preparing','running','stopping')").fetchone():
                    raise collaboration.Conflict('실행이 끝난 뒤 동시 실행 수를 바꾸세요.')
            self.store.set_setting('execution_parallelism',str(data['parallelism']))
        return {'parallelism':self.capacity()}

    def slot(self):
        for i in range(self.capacity()):
            fd=self._file_lock('execution-'+str(i)+'.lock')
            if fd is not None:return fd
        return None

    def start(self, task_id, data, *, flow_id=None, write_allowed=None, context="", validation_args=None):
        if not {'id','role','revision','mode'} <= set(data) or set(data)-{'id','role','revision','mode','parent','assignment','instruction'}:
            raise ValueError('실행 요청이 올바르지 않습니다.')
        instruction=collaboration.text(data['instruction'],'추가 지시',10000) if data.get('instruction') is not None else ''
        run_id = collaboration.identifier(data['id'])
        if data['role'] not in collaboration.ROLES or data['mode'] not in ('read-only', 'worktree'):
            raise ValueError('실행 단계·작업 권한이 올바르지 않습니다.')
        payload = json.dumps(dict(task_id=task_id,flow_id=flow_id,write_allowed=write_allowed,context=context,validation_args=validation_args,**data),sort_keys=True)
        with self.lock:
            if self.closed:
                raise ValueError('서버가 종료 중입니다.')
            with self.store.connect() as db:
                previous = db.execute('SELECT request_payload FROM workspace_runs WHERE id=?', (run_id,)).fetchone()
            if previous:
                if previous['request_payload'] != payload:
                    raise collaboration.Conflict('같은 실행 ID의 내용이 다릅니다.')
                return detail(self.store, run_id)
            task = collaboration.detail(self.store, task_id)
            if task['archived'] or task['revision'] != collaboration.revision(data['revision']):
                raise collaboration.Conflict('협업이 변경되었거나 보관되었습니다. 다시 확인하세요.')
            assigned = dict(task['roles'])
            if 'assignment' in data:assigned[data['role']]=data['assignment']
            selected = collaboration.roles(assigned)[data['role']]
            parallel = False
            if flow_id and write_allowed is False and data['role'] in ('test','review') and validation_args is None:
                with self.store.connect() as db:
                    row=db.execute('SELECT document FROM workspace_flows WHERE id=? AND task_id=?',(flow_id,task_id)).fetchone()
                flow_document=json.loads(row[0]) if row else {}
                group=flow_document.get('parallel_group') or {}
                parallel=(flow_document.get('status') in ('running','waiting_capacity') and group.get('stage')==data['role']
                          and group.get('parent')==data.get('parent') and any(member['run_id']==run_id and member['assignment']==selected for member in group.get('members',[])))
            if validation_args is not None:
                from .validation_worker import arguments
                from .browser_check import config
                if isinstance(validation_args,dict) and set(validation_args)=={'browser_suite'}:
                    from .browser_suite import module_name
                    if not flow_id or not module_name(validation_args['browser_suite']):
                        raise ValueError('브라우저 시험 모듈을 확인하세요.')
                else:
                    validation_args=config(validation_args,internal=True) if isinstance(validation_args,dict) else arguments(validation_args)
                selected={'tool':'validator','model':'','effort':'default'}
            else:
                if selected['tool'] != 'ollama':
                    try:executable(selected['tool'])
                    except MetadataError as exc:raise ValueError(str(exc)) from None
                elif not selected['model']:raise ValueError('설치된 Ollama 모델을 선택하세요.')
                models = self.catalog.snapshot()['tools'][selected['tool']]['models']
                chosen = next((m for m in models if m['value'] == selected['model']), None)
                if chosen is None or selected['effort'] not in chosen['efforts']:
                    raise ValueError('모델·노력 목록을 새로고침하고 담당 설정을 확인하세요.')
            with self.store.connect() as db:
                board = db.execute('SELECT directory,device_id FROM boards WHERE id=?', (task['board_id'],)).fetchone()
            if not board or board['device_id']:
                raise ValueError('Main 프로젝트만 실행할 수 있습니다.')
            try:
                project = Path(board['directory']).resolve(strict=True)
            except OSError:
                raise ValueError('프로젝트 폴더가 없습니다. 경로를 확인하세요.') from None
            if not project.is_dir() or project in (Path('/'), Path.home()):
                raise ValueError('프로젝트 폴더를 확인하세요.')
            parent = detail(self.store,collaboration.identifier(data['parent'])) if data.get('parent') else None
            if parent and (parent['task_id']!=task_id or parent['device_id'] or parent['status'] in ACTIVE or parent['project']!=str(project)):
                raise collaboration.Conflict('이 협업의 종료된 실행만 이어받을 수 있습니다.')
            if parent and parent['mode']=='worktree' and data['mode']!='worktree':
                raise ValueError('기존 작업본을 이어받을 때는 별도 작업본 모드를 유지하세요.')
            # Preparation can fail before a workspace exists. A retry must create
            # its own workspace instead of trying to attach to the empty path.
            if parent and parent['mode']=='worktree' and not parent['workspace'] and not parent['base_commit']:
                parent = None
            key=(parent.get('workspace_key') or parent['id']) if parent else run_id
            from .workspace_artifacts import answers
            handoff=(('이전 단계의 답변 (참고 자료):\n'+answers(self.store,parent['id'])+'\n') if parent else '')+context
            if instruction:handoff+='\n이번 실행에 대한 사용자 지시:\n'+instruction
            if len(handoff)>100000:raise ValueError('인계 내용이 너무 큽니다.')
            fd = self.slot()
            if fd is None:
                raise collaboration.Conflict('동시 실행 한도에 도달했습니다. 종료 후 다시 시작하거나 설정에서 한도를 바꾸세요.')
            workspace_fd = self._file_lock('workspace-'+key+'.lock',shared=True) if parallel else self._file_lock('workspace-'+key+'.lock')
            if workspace_fd is None:
                os.close(fd)
                raise collaboration.Conflict('이 작업본의 실행을 정리 중입니다. 잠시 후 다시 시도하세요.')
            validation_fd=self._file_lock('validation.lock') if selected['tool']=='validator' else None
            if selected['tool']=='validator' and validation_fd is None:
                os.close(fd);os.close(workspace_fd)
                raise collaboration.Conflict('검증 명령의 동시 실행 한도에 도달했습니다. 다른 검증이 끝나면 이어갑니다.')
            try:
                stamp = now()
                with self.store.connect() as db:
                    db.execute('BEGIN IMMEDIATE')
                    graph_rows=db.execute('SELECT document FROM task_graphs WHERE task_id=?',(task_id,)).fetchall()
                    if any(json.loads(row[0])['status'] not in ('applied','cancelled') for row in graph_rows):raise collaboration.Conflict('분업 계획을 종료한 뒤 이 작업을 직접 실행하세요.')
                    if db.execute("SELECT 1 FROM workspace_terminals WHERE task_id=? AND status='running'",(task_id,)).fetchone():raise collaboration.Conflict('수동 터미널을 종료한 뒤 AI 실행을 재개하세요.')
                    current = db.execute('SELECT revision,archived FROM collaboration_tasks WHERE id=?', (task_id,)).fetchone()
                    if not current or current['archived'] or current['revision'] != task['revision']:
                        raise collaboration.Conflict('협업이 변경되었습니다. 다시 확인하세요.')
                    flow=db.execute("SELECT id FROM workspace_flows WHERE task_id=? AND status NOT IN ('cancelled','applied','failed')",(task_id,)).fetchone()
                    if flow and flow['id']!=flow_id:
                        raise collaboration.Conflict('자동 협업을 종료한 뒤 직접 실행하세요.')
                    active=db.execute("SELECT id,flow_id,write_allowed,role FROM workspace_runs WHERE task_id=? AND status IN ('preparing','running','stopping')",(task_id,)).fetchall()
                    allowed_ids={m['run_id'] for m in group.get('members',[])} if parallel else set()
                    if active and (not parallel or any(row['id'] not in allowed_ids or row['flow_id']!=flow_id or row['write_allowed'] or row['role']!=data['role'] for row in active)):
                        raise collaboration.Conflict('이 협업은 이미 실행 중입니다.')
                    from . import task_routing
                    first = not db.execute('SELECT 1 FROM workspace_runs WHERE task_id=? LIMIT 1',(task_id,)).fetchone()
                    manifest = task_routing.for_run(db,task_id,data['role'],selected,first) if selected['tool']!='validator' else (task_routing.get(self.store,task_id) or {})
                    if flow_id and selected['tool']!='validator':
                        flow_manifest=task_routing.for_flow_run(db,flow_id,task_id,data['role'],selected)
                        if flow_manifest is not None:manifest=flow_manifest
                    from .policies import pin
                    policy = pin(db, task_id, task['board_id'])
                    db.execute('''INSERT INTO workspace_runs
                        (id,task_id,role,tool,model,effort,goal,project,mode,status,created_at,request_payload)
                        VALUES (?,?,?,?,?,?,?,?,?,'preparing',?,?)''',
                        (run_id, task_id, data['role'], selected['tool'], selected['model'], selected['effort'],
                         task['goal'], str(project), data['mode'], stamp, payload))
                    db.execute('UPDATE workspace_runs SET manifest_snapshot=? WHERE id=?',(json.dumps(manifest,ensure_ascii=False),run_id))
                    db.execute('UPDATE workspace_runs SET policy_snapshot=? WHERE id=?', (json.dumps(policy, ensure_ascii=False), run_id))
                    db.execute('UPDATE workspace_runs SET validation_args=?,instruction=? WHERE id=?',(json.dumps(validation_args or []),instruction,run_id))
                    db.execute('UPDATE workspace_runs SET parent_run=?,workspace_key=?,handoff=?,flow_id=?,write_allowed=? WHERE id=?',
                               (parent['id'] if parent else None,key,handoff,flow_id,int(write_allowed if write_allowed is not None else data['mode']=='worktree'),run_id))
                env = dict(os.environ, PYTHONPATH=str(Path(__file__).resolve().parent.parent), PYTHONDONTWRITEBYTECODE='1')
                inherited=(fd,workspace_fd)+((validation_fd,) if validation_fd is not None else ())
                child = subprocess.Popen(self.worker_command + [str(self.store.path.resolve()), run_id, *map(str,inherited)],
                                         stdin=subprocess.PIPE, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                         pass_fds=inherited, start_new_session=True, env=env)
                self.children[run_id] = child
                threading.Thread(target=self._reap, args=(run_id, child), daemon=True).start()
            except Exception:
                finish(self.store, run_id, 'failed', error='실행 프로세스를 시작하지 못했습니다.')
                raise
            finally:
                os.close(fd)
                os.close(workspace_fd)
                if validation_fd is not None:os.close(validation_fd)
        return detail(self.store, run_id)

    def _reap(self, run_id, child):
        child.wait()
        child.stdin.close()
        with self.lock:
            self.children.pop(run_id, None)
            status = detail(self.store, run_id)['status']
            if status in ACTIVE:
                finish(self.store, run_id, 'stopped' if status == 'stopping' else 'interrupted',
                       child.returncode, '중단 요청으로 종료했습니다.' if status == 'stopping' else '실행 프로세스가 예기치 않게 종료되었습니다.')

    def stop_run(self, run_id):
        with self.lock:
            run = detail(self.store, run_id)
            child = self.children.get(run_id)
            if run['status'] not in ACTIVE:
                return run
            if not child:
                raise ValueError('이전 실행을 정리 중입니다. 잠시 후 상태를 다시 확인하세요.')
            with self.store.connect() as db:
                db.execute("UPDATE workspace_runs SET status='stopping' WHERE id=? AND status IN ('preparing','running')", (run_id,))
            child.stdin.close()  # EOF is the supervisor's stop request; also happens on server crash.
            threading.Thread(target=self._ensure_stopped, args=(child,), daemon=True).start()
        return detail(self.store, run_id)

    @staticmethod
    def _ensure_stopped(child):
        try:
            child.wait(timeout=6)
        except subprocess.TimeoutExpired:
            try:
                os.killpg(child.pid, signal.SIGKILL)
            except ProcessLookupError:
                pass
            child.wait()

    def stop(self):
        self.terminals.stop()
        with self.lock:
            self.closed = True
            children = list(self.children.values())
            for child in children:
                child.stdin.close()
        for child in children:
            self._ensure_stopped(child)

"""Execution RPC over existing Herdr SSH transport and a user-only Unix socket.

Log ownership does not enable execution. Browser-authorized grant is separate,
revocable, tied to the owner, and never included in display/API responses.
"""
import base64
import hashlib
import hmac
import json
import os
from pathlib import Path
import secrets
import socket
import socketserver
import sqlite3
import threading
import time

from . import attachments, collaboration as c, executions as runs, model_catalog
from .remote import RemoteRejected
from .store import now
from . import workflows, policies
from .sync import PROTOCOL, _authorized, remote_id

MAX_REQUEST=256*1024


def socket_path(store):
    # AF_UNIX paths on macOS must fit 104 bytes; db path only contributes a digest.
    suffix=hashlib.sha256(str(store.path.resolve()).encode()).hexdigest()[:20]
    root=Path('/tmp')/('kanban-execution-'+str(os.getuid()))
    root.mkdir(mode=0o700,exist_ok=True)
    info=root.lstat()
    if root.is_symlink() or info.st_uid!=os.getuid() or info.st_mode&0o077:
        raise ValueError('원격 실행 소켓 폴더 권한이 올바르지 않습니다.')
    return root/(suffix+'.sock')


def forward(store,request):
    with socket.socket(socket.AF_UNIX,socket.SOCK_STREAM) as connection:
        connection.settimeout(18)
        try:connection.connect(str(socket_path(store)))
        except OSError:raise ValueError('원격 실행 서비스가 없습니다. 원격 Kanban을 업데이트·재시작하세요.') from None
        payload=json.dumps(request,ensure_ascii=False).encode()
        if len(payload)>(attachments.MAX_REQUEST if request.get('op')=='execution-image' else MAX_REQUEST):raise ValueError('원격 실행 요청이 너무 큽니다.')
        connection.sendall(payload+b'\n');connection.shutdown(socket.SHUT_WR)
        raw=bytearray()
        while True:
            block=connection.recv(65536)
            if not block:break
            raw.extend(block)
            if len(raw)>4*1024*1024:raise ValueError('원격 실행 응답이 너무 큽니다.')
    value=json.loads(raw)
    if not value.get('ok'):raise ValueError(value.get('error','원격 실행 오류'))
    return value['data']


class Service:
    def __init__(self,store,device):
        self.store,self.device=store,device
        self.models=model_catalog.Catalog(store)
        self.runner=runs.Manager(store,self.models)
        self.flows=workflows.Engine(store,self.runner)
        self.lock=threading.RLock()
        self.stopping=threading.Event()
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS execution_cancellations(id TEXT PRIMARY KEY,created_at TEXT NOT NULL)')
        service=self
        class Handler(socketserver.StreamRequestHandler):
            def handle(self):
                self.request.settimeout(18)
                try:
                    raw=self.rfile.readline(attachments.MAX_REQUEST+2)
                    if len(raw)>attachments.MAX_REQUEST+1:raise ValueError('요청이 너무 큽니다.')
                    request=json.loads(raw)
                    if len(raw)>MAX_REQUEST+1 and request.get('op')!='execution-image':raise ValueError('요청이 너무 큽니다.')
                    value=service.dispatch(request)
                    reply={'ok':True,'data':dict(value,protocol=PROTOCOL)}
                except (ValueError,TypeError,KeyError,OSError,sqlite3.Error) as exc:reply={'ok':False,'error':str(exc)}
                try:self.wfile.write(json.dumps(reply,ensure_ascii=False).encode())
                except (BrokenPipeError,ConnectionResetError):pass
        self.path=socket_path(store)
        # Only the installed collector holding its computer-wide lock creates this service.
        self.path.unlink(missing_ok=True)
        self.server=socketserver.ThreadingUnixStreamServer(str(self.path),Handler)
        self.server.daemon_threads=True
        os.chmod(self.path,0o600)
        self.thread=threading.Thread(target=self.server.serve_forever,daemon=True)
        self.guard=threading.Thread(target=self._guard,daemon=True)

    def start(self):
        self.models.start();self.flows.start_polling();self.thread.start();self.guard.start()

    def stop(self):
        self.stopping.set();self.guard.join(timeout=2)
        self.server.shutdown();self.server.server_close();self.flows.stop();self.runner.stop();self.models.stop();self.path.unlink(missing_ok=True)

    def _guard(self):
        from .polling import guarded
        while not self.stopping.wait(1):guarded('execution guard',self._check_grant)

    def _check_grant(self):
            with self.lock:
                owner=json.loads(self.store.setting('collector_owner','{}'))
                grant=json.loads(self.store.setting('execution_grant','{}'))
                if grant and grant.get('owner')!=owner.get('token_hash'):
                    with self.store.connect() as db:flow_ids=[r['id'] for r in db.execute("SELECT id FROM workspace_flows WHERE status IN ('running','waiting_capacity')")]
                    for identifier in flow_ids:self.flows.pause(identifier)
                    for identifier in list(self.runner.children):self.runner.stop_run(identifier)
                    self.store.set_setting('execution_grant','{}')

    def dispatch(self,request):
        if not isinstance(request,dict) or request.get('protocol')!=PROTOCOL:raise ValueError('실행 프로토콜이 맞지 않습니다.')
        op=request.get('op')
        with self.lock:
            with self.store.connect() as db:owner=_authorized(db,request)
            if op=='execution-info':
                grant=json.loads(self.store.setting('execution_grant','{}'))
                return {'available':True,'granted':grant.get('owner')==owner['token_hash'],'parallelism':self.runner.capacity(),'plan_approval':True}
            if op=='execution-authorize':
                # Idempotent candidate token is persisted by Main before transmission.
                token=request.get('execution_token')
                if not isinstance(token,str) or len(token)!=64:raise ValueError('실행 연결 키가 올바르지 않습니다.')
                self.store.set_setting('execution_grant',json.dumps({'owner':owner['token_hash'],'digest':hashlib.sha256(token.encode()).hexdigest()}))
                return {'granted':True}
            grant=json.loads(self.store.setting('execution_grant','{}'))
            token=request.get('execution_token','')
            if op not in ('execution-output','execution-flow-get') and (not isinstance(token,str) or grant.get('owner')!=owner['token_hash'] or
                not hmac.compare_digest(grant.get('digest',''),hashlib.sha256(token.encode()).hexdigest())):
                raise ValueError('원격 실행 권한이 없습니다. Main 설정에서 실행 연결을 허용하세요.')
            if op=='execution-revoke':
                with self.store.connect() as db:ids=[r['id'] for r in db.execute("SELECT id FROM workspace_flows WHERE status IN ('running','waiting_capacity')")]
                for identifier in ids:self.flows.pause(identifier)
                for run_id in list(self.runner.children):self.runner.stop_run(run_id)
                self.store.set_setting('execution_grant','{}');return {'granted':False}
            if op=='execution-policy-get':return {'policy':policies.current(self.store,request['board_id']),'pending_draft':policies.pending(self.store,request['board_id'])}
            if op=='execution-policy-discard':return policies.discard(self.store,request['board_id'])
            if op=='execution-policy-preview':return policies.preview(self.store,request['board_id'])
            if op=='execution-policy-approve':return policies.approve(self.store,request['data'])
            if op=='execution-task-policy':return {'policy':policies.snapshot(self.store,request['task_id'])}
            if op=='execution-models':return self.models.get()
            if op=='execution-image':return attachments.save(self.store,{'data':request['data']})
            if op=='execution-graph-prepare':
                from .remote_graph import prepare
                return prepare(self,request['data'])
            if op=='execution-graph-export':
                from .remote_graph import export
                return export(self,request['id'])
            if op=='execution-projects':return {'projects':[b for b in self.store.boards() if not b.get('device_id') and b.get('origin')!='internal']}
            if op=='execution-configure':return self.runner.configure(request['settings'])
            if op=='execution-flow-create':
                task=self._task(request['task']);data=dict(request['flow'],revision=task['revision'])
                with self.store.connect() as db:
                    if db.execute('SELECT 1 FROM execution_cancellations WHERE id=?',('flow:'+c.identifier(data['id']),)).fetchone():raise ValueError('취소한 자동 협업입니다.')
                return {'flow':self.flows.create(task['id'],data)}
            if op=='execution-flow-get':
                state=workflows.detail(self.store,request['id'])
                return {'flow':state,'runs':[r for r in runs.listing(self.store,state['task_id']) if r.get('flow_id')==state['id']]}
            if op=='execution-flow-pause':
                identifier=c.identifier(request['id'])
                if request.get('cancel'):
                    with self.store.connect() as db:db.execute('INSERT OR IGNORE INTO execution_cancellations VALUES (?,?)',('flow:'+identifier,now()))
                with self.store.connect() as db:exists=db.execute('SELECT 1 FROM workspace_flows WHERE id=?',(identifier,)).fetchone()
                if not exists and request.get('cancel'):return {'cancelled':True}
                return {'flow':self.flows.pause(identifier,cancel=request.get('cancel',False))}
            if op=='execution-flow-resume':return {'flow':self.flows.resume(request['id'],request['data'])}
            if op=='execution-flow-plan':return {'flow':self.flows.plan(request['id'],request['data'])}
            if op=='execution-flow-revise':return {'flow':self.flows.revise(request['id'],request['data'])}
            if op=='execution-flow-settle':return {'flow':self.flows.settle(request['id'],request['data'])}
            if op=='execution-flow-restore':return {'flow':self.flows.restore(request['id'],request['data'])}
            if op=='execution-flow-confirm':return {'flow':self.flows.confirm(request['id'],request['data'])}
            if op=='execution-flow-accept':return {'flow':self.flows.accept(request['id'],request['data'])}
            if op=='execution-flow-answers':return {'flow':self.flows.answer(request['id'],request['data'])}
            if op=='execution-run-diff':
                from .workspace_artifacts import run_diff
                value=run_diff(self.store,request['id'])
                if len(json.dumps(value,ensure_ascii=False).encode())>3*1024*1024:raise ValueError('원격 변경 응답이 3MB를 넘습니다. 원격 작업 폴더에서 확인하세요.')
                return value
            if op=='execution-flow-diff':
                value=self.flows.diff(request['id'])
                if len(json.dumps(value,ensure_ascii=False).encode())>3*1024*1024:raise ValueError('원격 변경 응답이 3MB를 넘습니다. 원격 작업 폴더에서 확인하세요.')
                return value
            if op=='execution-flow-apply':return {'flow':self.flows.apply(request['id'],request['data'])}
            if op=='execution-start':
                task=request['task'];data=request['run'];c.identifier(task['id']);c.identifier(data['id'])
                with self.store.connect() as db:
                    if db.execute('SELECT 1 FROM execution_cancellations WHERE id=?',(data['id'],)).fetchone():raise ValueError('취소한 실행 요청입니다.')
                    exists=db.execute('SELECT 1 FROM workspace_runs WHERE id=?',(data['id'],)).fetchone()
                # A lost start response can be recovered by ID without replaying it.
                if exists:
                    existing=runs.detail(self.store,data['id'])
                    if existing['task_id']!=task['id']:raise ValueError('실행 ID가 다른 협업에 속합니다.')
                    return {'run':existing}
                old=self._task(task)
                data=dict(data,revision=old['revision'])
                return {'run':self.runner.start(task['id'],data)}
            if op=='execution-stop':
                identifier=c.identifier(request['id'])
                with self.store.connect() as db:
                    db.execute('INSERT OR IGNORE INTO execution_cancellations VALUES (?,?)',(identifier,now()))
                    exists=db.execute('SELECT 1 FROM workspace_runs WHERE id=?',(identifier,)).fetchone()
                return {'run':self.runner.stop_run(identifier) if exists else None,'cancelled':True}
            if op=='execution-output':
                identifier=c.identifier(request['id'])
                with self.store.connect() as db:exists=db.execute('SELECT 1 FROM workspace_runs WHERE id=?',(identifier,)).fetchone()
                if not exists:return {'found':False}
                result=runs.output(self.store,identifier,request.get('after',0));selected=[];size=0
                for event in result['events']:
                    size+=len(json.dumps(event,ensure_ascii=False).encode())
                    if size>512*1024 and selected:break
                    selected.append(event)
                result.update(events=selected,cursor=selected[-1]['seq'] if selected else request.get('after',0),more=result['more'] or len(selected)<len(result['events']),found=True)
                return result
            raise ValueError('지원하지 않는 원격 실행 요청입니다.')


    def _task(self,task):
        c.identifier(task['id'])
        with self.store.connect() as db:existing=db.execute('SELECT * FROM collaboration_tasks WHERE id=?',(task['id'],)).fetchone()
        payload={k:task[k] for k in ('id','board_id','title','goal','roles')}
        if existing:
            old=c.detail(self.store,task['id'])
            if old['board_id']!=task['board_id']:raise ValueError('원격 프로젝트가 바뀌었습니다.')
            if old['archived']:old=c.update(self.store,task['id'],{'revision':old['revision'],'archived':False})
            if any(old[k]!=task[k] for k in ('title','goal','roles')):
                old=c.update(self.store,task['id'],{k:payload[k] for k in ('title','goal','roles')}|{'revision':old['revision']})
        else:old=c.create(self.store,payload)
        return old

class Gateway:
    def __init__(self,store,remote):
        self.store,self.remote=store,remote
        self.sent_images=set()
        self.lock=threading.RLock();self.stopping=threading.Event()
        self.thread=threading.Thread(target=self._loop,daemon=True)
        with store.connect() as db:
            db.execute('CREATE TABLE IF NOT EXISTS execution_remote_grants(device_id TEXT PRIMARY KEY,token TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS workspace_remote_flows(id TEXT PRIMARY KEY,task_id TEXT NOT NULL,device_id TEXT NOT NULL,document TEXT NOT NULL,request_payload TEXT NOT NULL)')
            db.execute('CREATE TABLE IF NOT EXISTS execution_remote_events(run_id TEXT NOT NULL,remote_seq INTEGER NOT NULL,PRIMARY KEY(run_id,remote_seq))')

    def _call(self,device_id,op,**args):
        device=self.remote._device(device_id)
        if device['status']=='연결 해제':raise ValueError('원격 연결이 해제되었습니다.')
        with self.store.connect() as db:row=db.execute('SELECT token FROM execution_remote_grants WHERE device_id=?',(device_id,)).fetchone()
        token=row['token'] if row else ''
        # Pasted images are marks in the text. Their files go first, once per computer.
        for name in attachments.names(json.dumps(args,ensure_ascii=False)):
            if (device_id,name) in self.sent_images or not attachments.find(self.store,name):continue
            data=base64.b64encode(attachments.load(self.store,name)[0]).decode()
            try:self.remote.transport.rpc(device['machine'],dict(self.remote._request(device,'execution-image'),execution_token=token,data=data))
            except RemoteRejected as exc:raise RemoteRejected('원격 컴퓨터에 이미지를 보내지 못했습니다. 원격 Kanban을 업데이트한 뒤 다시 시도하세요. ('+str(exc)[:200]+')') from None
            self.sent_images.add((device_id,name))
        return self.remote.transport.rpc(device['machine'],dict(self.remote._request(device,op),execution_token=token,**args))

    def devices(self):
        with self.store.connect() as db:grants={r['device_id'] for r in db.execute('SELECT device_id FROM execution_remote_grants')}
        return [dict(d,execution_granted=d['id'] in grants) for d in self.remote.devices()]

    def authorize(self,device_id):
        with self.lock:
            self.remote._device(device_id)
            with self.store.connect() as db:db.execute('INSERT OR IGNORE INTO execution_remote_grants VALUES (?,?)',(device_id,secrets.token_hex(32)))
            self._call(device_id,'execution-authorize')
            self.refresh_projects(device_id)
        return {'granted':True}

    def revoke(self,device_id):
        self._call(device_id,'execution-revoke')
        with self.store.connect() as db:db.execute('DELETE FROM execution_remote_grants WHERE device_id=?',(device_id,))
        return {'granted':False}

    def refresh_projects(self,device_id):
        result=self._call(device_id,'execution-projects')
        with self.store.connect() as db:
            for b in result['projects']:
                c.identifier(b['id'])
                db.execute("INSERT INTO boards(id,name,directory,created_at,origin,device_id,remote_directory) VALUES (?,?,?,?,'manual',?,?) ON CONFLICT(id) DO UPDATE SET name=excluded.name,remote_directory=excluded.remote_directory",
                           (remote_id(device_id,b['id']),b['name'],'remote://'+device_id+'/'+b['id'],b['created_at'],device_id,b['directory']))
        return {'projects':[b for b in self.store.boards() if b.get('device_id')==device_id]}

    def policy_target(self,board_id):
        with self.store.connect() as db:board=db.execute('SELECT directory,device_id FROM boards WHERE id=?',(board_id,)).fetchone()
        if not board or not board['device_id']:raise ValueError('원격 프로젝트를 선택하세요.')
        return board['device_id'],board['directory'].rsplit('/',1)[-1]
    def prepare_graph(self,board_id,data):
        from .remote_graph import CHILD_GOAL
        device,remote_board=self.policy_target(board_id)
        result=self._call(device,'execution-graph-prepare',data=dict(data,board_id=remote_board))
        board=result['board'];remote_task=result['task'];local_board=remote_id(device,board['id'])
        with self.store.connect() as db:
            db.execute("INSERT OR IGNORE INTO boards(id,name,directory,created_at,origin,device_id,remote_directory) VALUES (?,?,?,?,'internal',?,?)",(local_board,board['name'],'remote://'+device+'/'+board['id'],board['created_at'],device,board['directory']))
            exists=db.execute('SELECT 1 FROM collaboration_tasks WHERE id=?',(remote_task['id'],)).fetchone()
        if not exists:c.create(self.store,dict(id=remote_task['id'],board_id=local_board,title=remote_task['title'],goal=remote_task['goal'],roles=remote_task['roles']),goal_limit=CHILD_GOAL)
        with self.store.connect() as db:db.execute('INSERT OR IGNORE INTO task_policies VALUES (?,?,?)',(remote_task['id'],json.dumps(data['policy'],ensure_ascii=False),now()))
        return c.detail(self.store,remote_task['id'])
    def policy_current(self,board_id):
        device,remote_board=self.policy_target(board_id)
        return self._call(device,'execution-policy-get',board_id=remote_board)
    def policy_discard(self,board_id):
        device,remote_board=self.policy_target(board_id)
        return self._call(device,'execution-policy-discard',board_id=remote_board)
    def policy_preview(self,board_id):
        device,remote_board=self.policy_target(board_id)
        return dict(self._call(device,'execution-policy-preview',board_id=remote_board),device_id=device)
    def models(self,device_id):return self._call(device_id,'execution-models')

    def start(self,task_id,data):
        if not {'id','role','revision','mode'}<=set(data) or set(data)-{'id','role','revision','mode','parent','assignment','instruction'}:raise ValueError('원격 실행 요청 오류')
        instruction=c.text(data['instruction'],'추가 지시',10000) if data.get('instruction') is not None else ''
        identifier=c.identifier(data['id']);task=c.detail(self.store,task_id)
        if task['revision']!=c.revision(data['revision']) or task['archived']:raise c.Conflict('협업이 변경되었습니다. 다시 확인하세요.')
        with self.store.connect() as db:board=db.execute('SELECT * FROM boards WHERE id=?',(task['board_id'],)).fetchone()
        device=board['device_id'];self.remote._device(device)
        request=json.dumps(dict(task_id=task_id,**data),sort_keys=True)
        with self.lock:
            with self.store.connect() as db:
                db.execute('BEGIN IMMEDIATE')
                previous=db.execute('SELECT request_payload FROM workspace_runs WHERE id=?',(identifier,)).fetchone()
                if previous:
                    if previous['request_payload']!=request:raise c.Conflict('동일 실행 ID의 내용이 다릅니다.')
                    return runs.detail(self.store,identifier)
                if db.execute("SELECT 1 FROM workspace_runs WHERE task_id=? AND status IN ('preparing','running','stopping')",(task_id,)).fetchone():raise c.Conflict('이미 실행 중인 협업입니다.')
                selected=data.get('assignment',task['roles'].get(data['role']))
                assigned=dict(task['roles']);assigned[data['role']]=selected;c.roles(assigned)
                db.execute('''INSERT INTO workspace_runs(id,task_id,role,tool,model,effort,goal,project,mode,status,created_at,request_payload,device_id,parent_run)
                    VALUES (?,?,?,?,?,?,?,?,?,'preparing',?,?,?,?)''',(identifier,task_id,data['role'],selected['tool'],selected['model'],selected['effort'],task['goal'],board['remote_directory'],data['mode'],now(),request,device,data.get('parent')))
                db.execute('UPDATE workspace_runs SET instruction=? WHERE id=?',(instruction,identifier))
            remote_task={k:task[k] for k in ('id','title','goal','roles')};remote_task['board_id']=board['directory'].rsplit('/',1)[-1]
            try:
                self._call(device,'execution-start',task=remote_task,run=data)
                self.poll(identifier)
            except (ValueError,OSError) as exc:
                # The request may have started before a disconnect. Never submit a new ID.
                from .remote import RemoteRejected
                if isinstance(exc,RemoteRejected):runs.finish(self.store,identifier,'failed',error=str(exc)[:600])
                else:
                    with self.store.connect() as db:db.execute('UPDATE workspace_runs SET error=? WHERE id=?',('전달 여부 확인 중: '+str(exc)[:600],identifier))
        return runs.detail(self.store,identifier)

    def poll(self,identifier):
        run=runs.detail(self.store,identifier)
        value=self._call(run['device_id'],'execution-output',id=identifier,after=run['remote_cursor'])
        if not value.get('found'):return
        source=value['run']
        if source['id']!=identifier:raise ValueError('원격 실행 ID 불일치')
        with self.store.connect() as db:
            db.execute('BEGIN IMMEDIATE')
            for event in value['events']:
                inserted=db.execute('INSERT OR IGNORE INTO execution_remote_events VALUES (?,?)',(identifier,event['seq'])).rowcount
                if inserted:db.execute('INSERT INTO workspace_run_output(run_id,channel,text,created_at) VALUES (?,?,?,?)',(identifier,event['channel'],event['text'],event['created_at']))
            policy=source.get('policy_snapshot','{}')
            db.execute('UPDATE workspace_runs SET policy_snapshot=?,manifest_snapshot=? WHERE id=?',(policy,source.get('manifest_snapshot','{}'),identifier))
            document=json.loads(policy)
            if document.get('sha256'):
                policies.prompt(document)
                db.execute('INSERT OR IGNORE INTO task_policies VALUES (?,?,?)',(run['task_id'],policy,now()))
            # Keep pulling until the final batch is safely local before marking terminal.
            status=source['status'] if not value['more'] else 'running'
            db.execute('UPDATE workspace_runs SET status=?,workspace=?,base_commit=?,finished_at=?,exit_code=?,error=?,session_id=?,failure_kind=?,remote_cursor=? WHERE id=?',
                       (status,source['workspace'],source['base_commit'],source['finished_at'],source['exit_code'],source['error'],source['session_id'],source.get('failure_kind'),value['cursor'],identifier))

    def stop_run(self,identifier):
        run=runs.detail(self.store,identifier)
        reply=self._call(run['device_id'],'execution-stop',id=identifier)
        if reply.get('run'):self.poll(identifier)
        else:runs.finish(self.store,identifier,'stopped',error='원격 전달을 취소했습니다.')
        return runs.detail(self.store,identifier)

    def _loop(self):
        from .polling import guarded
        while not self.stopping.wait(2):guarded('remote execution',self._poll_all)

    def _poll_all(self):
            with self.store.connect() as db:flow_ids=[r['id'] for r in db.execute("SELECT id FROM workspace_remote_flows WHERE status NOT IN ('cancelled','applied','failed')")]
            for flow_id in flow_ids:
                if self.stopping.is_set():return
                try:
                    state=self.flow_detail(flow_id)
                    if state.get('status') not in ('cancelled','applied','failed'):self.poll_flow(flow_id)
                except Exception as exc:  # one unreadable answer must not hold up the other flows and runs
                    with self.store.connect() as db:
                        row=db.execute('SELECT document FROM workspace_remote_flows WHERE id=?',(flow_id,)).fetchone()
                        if row:
                            state=json.loads(row['document']);state['sync_error']='연결 복구 대기: '+str(exc)[:600]
                            db.execute('UPDATE workspace_remote_flows SET document=? WHERE id=?',(json.dumps(state,ensure_ascii=False),flow_id))
            with self.store.connect() as db:ids=[r['id'] for r in db.execute("SELECT id FROM workspace_runs WHERE device_id!='' AND status IN ('preparing','running','stopping')")]
            for identifier in ids:
                if self.stopping.is_set():return
                try:self.poll(identifier)
                except Exception as exc:
                    with self.store.connect() as db:db.execute('UPDATE workspace_runs SET error=? WHERE id=?',('연결 복구 대기: '+str(exc)[:600],identifier))

    def start_polling(self):self.thread.start()
    def stop(self):self.stopping.set();self.thread.join(timeout=22)

    def flow_detail(self,identifier):
        c.identifier(identifier)
        with self.store.connect() as db:row=db.execute('SELECT document FROM workspace_remote_flows WHERE id=?',(identifier,)).fetchone()
        if not row:raise ValueError('원격 자동 협업을 찾을 수 없습니다.')
        return json.loads(row['document'])

    def _cache_flow(self,state,device):
        state=dict(state,device_id=device)
        with self.store.connect() as db:db.execute('UPDATE workspace_remote_flows SET document=?,status=? WHERE id=?',(json.dumps(state,ensure_ascii=False),state['status'],state['id']))
        return state

    def create_flow(self,task_id,data):
        if not {'id','revision','validation','max_retries'}<=set(data) or set(data)-{'id','revision','validation','max_retries','max_seconds','max_runs','preparation','browser'}:raise ValueError('자동 협업 요청 오류')
        from .browser_check import config
        config(data.get('browser'))
        from .validation_worker import arguments
        if type(data.get('preparation',False)) is not bool:raise ValueError('작업 준비 설정을 확인하세요.')
        arguments(data['validation'])
        if type(data['max_retries']) is not int or not 0<=data['max_retries']<=2:raise ValueError('자동 수정은 0~2회입니다.')
        max_seconds,max_runs=data.get('max_seconds',1800),data.get('max_runs',12)
        if data.get('preparation') and type(max_runs) is int and max_runs<6:raise ValueError('작업 준비를 포함한 협업은 최소 6회 실행 예산이 필요합니다.')
        if type(max_seconds) is not int or not 60<=max_seconds<=7200 or type(max_runs) is not int or not 5<=max_runs<=20:raise ValueError('실행 예산은 60~7200초, 5~20회 범위로 지정하세요.')
        task=c.detail(self.store,task_id)
        if task['revision']!=data.get('revision') or task['archived']:raise c.Conflict('협업이 변경되었습니다.')
        c.identifier(data['id'])
        with self.store.connect() as db:board=db.execute('SELECT * FROM boards WHERE id=?',(task['board_id'],)).fetchone()
        device=board['device_id'];request=json.dumps(dict(task_id=task_id,**data),sort_keys=True)
        state=dict(id=data['id'],task_id=task_id,device_id=device,status='dispatching',stage='preparation' if data.get('preparation') else 'plan',attempts=[],roles=task['roles'],retries=0,max_retries=data['max_retries'],max_seconds=max_seconds,max_runs=max_runs,created_at=now(),error=None)
        with self.store.connect() as db:
            previous=db.execute('SELECT request_payload FROM workspace_remote_flows WHERE id=?',(data['id'],)).fetchone()
            if previous:
                if previous['request_payload']!=request:raise c.Conflict('같은 자동 협업 ID의 내용이 다릅니다.')
                return self.flow_detail(data['id'])
            db.execute('INSERT INTO workspace_remote_flows(id,task_id,device_id,document,request_payload) VALUES (?,?,?,?,?)',(data['id'],task_id,device,json.dumps(state),request))
        remote_task={k:task[k] for k in ('id','title','goal','roles')};remote_task['board_id']=board['directory'].rsplit('/',1)[-1]
        try:
            # Older endpoints reject the added field before launching a worker.
            # Never let an old collector silently skip Main's plan-approval step.
            result=self._call(device,'execution-flow-create',task=remote_task,flow=dict(data,plan_gate=True))
            state=result['flow']
        except (ValueError,OSError) as exc:
            from .remote import RemoteRejected
            state.update(status='failed' if isinstance(exc,RemoteRejected) else 'dispatching',error=str(exc)[:600])
        return self._cache_flow(state,device)

    def poll_flow(self,identifier):
        state=self.flow_detail(identifier);device=state['device_id']
        result=self._call(device,'execution-flow-get',id=identifier)
        state=self._cache_flow(result['flow'],device)
        task=c.detail(self.store,state['task_id'])
        with self.store.connect() as db:board=db.execute('SELECT remote_directory FROM boards WHERE id=?',(task['board_id'],)).fetchone()
        for source in result['runs']:
            with self.store.connect() as db:
                db.execute('''INSERT OR IGNORE INTO workspace_runs(id,task_id,role,tool,model,effort,goal,project,mode,status,created_at,request_payload,device_id,parent_run,flow_id)
                    VALUES (?,?,?,?,?,?,?,?,?,'preparing',?,'remote-flow',?,?,?)''',(source['id'],state['task_id'],source['role'],source['tool'],source['model'],source['effort'],task['goal'],board['remote_directory'],source['mode'],source['created_at'],device,source.get('parent_run'),identifier))
            local=runs.detail(self.store,source['id'])
            if local['status'] in runs.ACTIVE:self.poll(source['id'])
        return state

    def flow_action(self,identifier,action,**args):
        state=self.flow_detail(identifier);device=state['device_id']
        result=self._call(device,'execution-flow-'+action,id=identifier,**args)
        if result.get('cancelled'):
            state.update(status='cancelled',error='원격 전달을 취소했습니다.');return self._cache_flow(state,device)
        return self._cache_flow(result['flow'],device) if 'flow' in result else result

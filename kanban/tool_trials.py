"""Matched isolated trial preparation and durable comparison without source apply."""
import json
from pathlib import Path
import threading
import uuid
from . import collaboration as c, policies, tool_registry, task_routing, capabilities, executions, workflows, evaluations
from .git_setup import baseline
from .validation_worker import arguments
from .store import now


def migrate(db):
    db.execute('CREATE TABLE IF NOT EXISTS tool_trials(id TEXT PRIMARY KEY,document TEXT NOT NULL,updated_at TEXT NOT NULL)')


def listing(store):
    with store.connect() as db:return [json.loads(r[0]) for r in db.execute('SELECT document FROM tool_trials ORDER BY updated_at DESC LIMIT 100')]


def prepare(store, flows, data):
    if set(data)!={'task_id','baseline_release','candidate_release','role','validation','max_seconds','max_runs'}:raise ValueError('시험 과제·두 버전·담당·검증·예산을 지정하세요.')
    if data['role'] not in c.ROLES or data['baseline_release']==data['candidate_release']:raise ValueError('서로 다른 두 버전과 담당을 선택하세요.')
    arguments(data['validation'])
    if type(data['max_seconds']) is not int or not 60<=data['max_seconds']<=7200 or type(data['max_runs']) is not int or not 5<=data['max_runs']<=20:raise ValueError('시험 실행 예산을 확인하세요.')
    task=c.detail(store,data['task_id'])
    if task['archived']:raise ValueError('보관된 과제는 시험할 수 없습니다.')
    with store.connect() as db:board=db.execute('SELECT directory,device_id FROM boards WHERE id=?',(task['board_id'],)).fetchone()
    if board['device_id']:raise ValueError('비교 시험은 Main의 격리 작업본에서 준비하세요.')
    releases=[tool_registry.release(store,data[side+'_release']) for side in ('baseline','candidate')]
    installed={r['id'] for r in tool_registry.listing(store) if r['enabled']}
    if any(r['kind']!='skill' for r in releases) or releases[0]['name']!=releases[1]['name']:raise ValueError('같은 문서형 스킬의 두 버전으로 시험하세요.')
    common=set(releases[0]['capabilities'])&set(releases[1]['capabilities'])
    if not common:raise ValueError('비교할 공통 기능이 없습니다.')
    assignment=task['roles'][data['role']];version=capabilities.host_version(assignment['tool'])
    if not version:raise ValueError('담당 CLI 버전을 확인할 수 없습니다.')
    permissions=sorted(set(releases[0]['permissions'])|set(releases[1]['permissions']))
    # New permissions need an independent review, not implicit acceptance here.
    if releases[0]['permissions']!=releases[1]['permissions']:raise ValueError('권한이 달라진 후보는 별도 검토 후 시험 구성을 준비하세요.')
    combo=dict(host=assignment['tool'],host_version=version,model=assignment['model'] or 'default',device='main',auth='not-required' if assignment['tool']=='ollama' else 'configured',permissions=permissions)
    for release in releases:
        tool_registry.verify(store,release)
        checks=capabilities.status(store,release['id'],combo)
        if release['id'] not in installed or any(checks[s]['status']!='passed' for s in ('metadata','connection')):raise ValueError('두 버전을 설치하고 동일 담당·모델·권한 조합으로 연결 확인을 완료하세요.')
    root=Path(board['directory']).resolve(strict=True)
    base=baseline(root,store.path.resolve().parent,lambda _:None)
    with store.connect() as db:policy=policies.pin(db,task['id'],task['board_id'])
    identifier=uuid.uuid4().hex
    state=dict(id=identifier,status='preparing',source_task=task['id'],base_commit=base,created_at=now(),request=data,arms=[])
    def save():
        with store.connect() as db:db.execute('INSERT INTO tool_trials VALUES (?,?,?) ON CONFLICT(id) DO UPDATE SET document=excluded.document,updated_at=excluded.updated_at',(identifier,json.dumps(state,ensure_ascii=False),now()))
    save()
    try:
        for side,release in zip(('baseline','candidate'),releases):
            workspace=store.path.resolve().parent/'trials'/identifier/side;workspace.parent.mkdir(parents=True,exist_ok=True)
            executions.git(root,'-c','core.hooksPath=/dev/null','worktree','add','--detach',str(workspace),base,timeout=60)
            trial_board=store.create_board('도구 비교 · '+side,str(workspace),origin='internal')
            child=c.create(store,dict(id=uuid.uuid4().hex,board_id=trial_board['id'],title=task['title']+' · '+side,goal=task['goal'],roles=task['roles']))
            with store.connect() as db:db.execute('INSERT INTO task_policies VALUES (?,?,?)',(child['id'],json.dumps(policy,ensure_ascii=False),now()))
            task_routing.configure(store,dict(task_id=child['id'],required=[dict(role=data['role'],capability=sorted(common)[0])],preference='quality',combinations={data['role']:combo},allow_delegation=False,trial=True,release_ids=[release['id']]))
            flow=flows.create(child['id'],dict(id=uuid.uuid4().hex,revision=1,validation=data['validation'],max_retries=1,max_seconds=data['max_seconds'],max_runs=data['max_runs']))
            state['arms'].append(dict(side=side,task_id=child['id'],flow_id=flow['id'],release_id=release['id']));save()
        state['status']='running';save()
    except Exception as exc:
        for arm in state['arms']:flows.pause(arm['flow_id'],cancel=True)
        state.update(status='failed',error=str(exc)[:500]);save();raise
    return state


class Monitor:
    def __init__(self,store):
        self.store=store;self.stop_event=threading.Event();self.lock=threading.RLock();self.thread=threading.Thread(target=self.loop,daemon=True)
        # Interrupted construction is never replayed into duplicate runs.
        with store.connect() as db:
            for row in db.execute('SELECT id,document FROM tool_trials').fetchall():
                state=json.loads(row[1])
                if state['status']=='preparing':
                    state.update(status='failed',error='시험 준비 중 서버가 재시작되었습니다. 만들어진 작업을 확인하세요.')
                    db.execute('UPDATE tool_trials SET document=? WHERE id=?',(json.dumps(state,ensure_ascii=False),row[0]))
    def tick(self):
        with self.lock:
            for state in listing(self.store):
                if state['status']!='running':continue
                stages=[workflows.detail(self.store,a['flow_id'])['status'] for a in state['arms']]
                if not all(s in ('awaiting_approval','applied','failed','cancelled','budget_exhausted') for s in stages):continue
                try:
                    data={a['side']+'_flow':a['flow_id'] for a in state['arms']};data.update({a['side']+'_release':a['release_id'] for a in state['arms']})
                    # Recover an already committed comparison after process interruption.
                    existing=next((v for v in evaluations.listing(self.store)['evaluations'] if v['baseline']['flow_id']==data['baseline_flow'] and v['candidate']['flow_id']==data['candidate_flow']),None)
                    comparison=existing or evaluations.compare(self.store,data)
                    state.update(status='completed',evaluation_id=comparison['id'],passed=comparison['passed'])
                except (ValueError,c.Conflict) as exc:state.update(status='failed',error=str(exc)[:500])
                with self.store.connect() as db:db.execute('UPDATE tool_trials SET document=?,updated_at=? WHERE id=?',(json.dumps(state,ensure_ascii=False),now(),state['id']))
    def start(self):self.thread.start()
    def stop(self):self.stop_event.set();self.thread.join(timeout=5) if self.thread.is_alive() else None
    def loop(self):
        from .polling import guarded
        while not self.stop_event.wait(2):
            guarded('tool trial',self.tick)

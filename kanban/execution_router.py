"""Route browser-authorized actions to Main or the selected Remote."""
from . import collaboration as c, executions as runs, workflows

class Router:
    def __init__(self,store,runner,gateway,engine):
        self.store,self.runner,self.gateway,self.engine=store,runner,gateway,engine

    def device(self,task_id):
        task=c.detail(self.store,task_id)
        with self.store.connect() as db:row=db.execute('SELECT device_id FROM boards WHERE id=?',(task['board_id'],)).fetchone()
        return row['device_id']

    def start(self,task_id,data):
        if self.device(task_id):return self.gateway.start(task_id,data)
        return self.runner.start(task_id,data)

    def stop_run(self,identifier):
        run=runs.detail(self.store,identifier)
        return (self.gateway if run['device_id'] else self.runner).stop_run(identifier)

    def run_diff(self,identifier):
        run=runs.detail(self.store,identifier)
        if run['device_id']:return self.gateway._call(run['device_id'],'execution-run-diff',id=identifier)
        from .workspace_artifacts import run_diff
        return run_diff(self.store,identifier)

    def flows(self,task_id):
        if not self.device(task_id):return workflows.listing(self.store,task_id)
        with self.store.connect() as db:ids=[r['id'] for r in db.execute('SELECT id FROM workspace_remote_flows WHERE task_id=? ORDER BY rowid DESC LIMIT 30',(task_id,))]
        return [self.gateway.flow_detail(i) for i in ids]

    def create_flow(self,task_id,data):
        if self.device(task_id):return self.gateway.create_flow(task_id,data)
        return self.engine.create(task_id,data)

    def _remote_flow(self,identifier):
        c.identifier(identifier)
        with self.store.connect() as db:return db.execute('SELECT 1 FROM workspace_remote_flows WHERE id=?',(identifier,)).fetchone() is not None

    def diff(self,identifier):
        if self._remote_flow(identifier):return self.gateway.flow_action(identifier,'diff')
        return self.engine.diff(identifier)

    def action(self,identifier,data):
        action=data.get('action');data={k:v for k,v in data.items() if k!='action'}
        remote=self._remote_flow(identifier)
        if action in ('pause','cancel') and not data:
            return self.gateway.flow_action(identifier,'pause',cancel=action=='cancel') if remote else self.engine.pause(identifier,cancel=action=='cancel')
        if not remote and action in ('criteria','undo'):return self.engine.control(identifier,action,data)
        if action=='resume':return self.gateway.flow_action(identifier,'resume',data=data) if remote else self.engine.resume(identifier,data)
        if action=='plan':return self.gateway.flow_action(identifier,'plan',data=data) if remote else self.engine.plan(identifier,data)
        if action=='answers':return self.gateway.flow_action(identifier,'answers',data=data) if remote else self.engine.answer(identifier,data)
        if action=='revise':return self.gateway.flow_action(identifier,'revise',data=data) if remote else self.engine.revise(identifier,data)
        if action in ('settle','restore'):return self.gateway.flow_action(identifier,action,data=data) if remote else getattr(self.engine,action)(identifier,data)
        if action=='confirm':return self.gateway.flow_action(identifier,'confirm',data=data) if remote else self.engine.confirm(identifier,data)
        if action=='accept':return self.gateway.flow_action(identifier,'accept',data=data) if remote else self.engine.accept(identifier,data)
        if action=='apply':return self.gateway.flow_action(identifier,'apply',data=data) if remote else self.engine.apply(identifier,data)
        raise ValueError('자동 협업 요청이 올바르지 않습니다.')

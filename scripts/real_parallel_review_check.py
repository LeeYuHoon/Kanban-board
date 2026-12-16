"""Actual Claude/Codex parallel test analysis and review in an isolated repository."""
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from kanban import collaboration as c, executions as r, workflows as w
from kanban.store import Store


def main():
    class Catalog:
        def snapshot(self):return {'tools':{tool:{'models':[{'value':'','efforts':['medium']}]} for tool in ('claude','codex')}}
    with tempfile.TemporaryDirectory(prefix='kanban-real-parallel-') as temporary:
        root=Path(temporary);project=root/'project';project.mkdir()
        for args in [('init',),('config','user.name','Acceptance'),('config','user.email','acceptance@example.invalid')]:r.git(project,*args)
        (project/'app.py').write_text('ANSWER=0\n')
        (project/'test_app.py').write_text('import unittest\nfrom app import ANSWER\nclass Check(unittest.TestCase):\n def test_answer(self): self.assertEqual(ANSWER,42)\n')
        r.git(project,'add','.');r.git(project,'commit','-m','fixture')
        store=Store(root/'state/db.sqlite3');board=store.create_board('Parallel acceptance',str(project))
        roles={role:dict(tool='codex',model='',effort='medium') for role in c.ROLES}
        for role in ('test','review'):roles[role]['additional']=[dict(tool='claude',model='',effort='medium')]
        task=c.create(store,dict(id=uuid.uuid4().hex,board_id=board['id'],title='Parallel review acceptance',goal='Change only app.py so ANSWER equals 42. Existing test_app.py must pass unchanged. No other feature or refactoring is required. During test and review, assess this exact goal read-only and return the requested JSON result.',roles=roles))
        runner=r.Manager(store,Catalog());runner.configure(dict(parallelism=2));engine=w.Engine(store,runner)
        peak=0;previous=None
        try:
            state=engine.create(task['id'],dict(id=uuid.uuid4().hex,revision=1,validation=['python3','-m','unittest','test_app'],max_retries=1,max_runs=20,max_seconds=1800))
            deadline=time.monotonic()+600
            while time.monotonic()<deadline:
                engine.tick(state['id']);state=w.detail(store,state['id'])
                with store.connect() as db:peak=max(peak,db.execute("SELECT count(*) FROM workspace_runs WHERE flow_id=? AND status IN ('preparing','running')",(state['id'],)).fetchone()[0])
                marker=(state['stage'],state['status'])
                if marker!=previous:print(json.dumps(dict(stage=marker[0],status=marker[1])),flush=True);previous=marker
                if state['status']=='awaiting_plan':state=engine.plan(state['id'],dict(revision=state['plan_revision'],text=state['plan'],approve=True))
                if state['status'] not in w.ACTIVE:break
                time.sleep(.2)
            groups=[*state.get('review_history',[]),*([state['parallel_group']] if state.get('parallel_group') else [])]
            report=dict(actual_models=True,status=state['status'],error=state.get('error'),peak_concurrent=peak,source_unchanged=(project/'app.py').read_text()=='ANSWER=0\n',groups=[])
            for group in groups:
                report['groups'].append(dict(stage=group['stage'],round=group['round'],digest=group['digest'],members=[dict(host=m['assignment']['tool'],status=m['status'],result=m.get('result')) for m in group['members']],result=group.get('result')))
            report['passed']=state['status']=='awaiting_approval' and peak==2 and report['source_unchanged'] and all(any(g['stage']==stage and g.get('result',{}).get('approved') for g in report['groups']) for stage in ('test','review'))
        finally:engine.stop();runner.stop()
    target=Path(__file__).resolve().parents[1]/'.local/real-parallel-review-check.json';target.write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps(dict(passed=report['passed'],peak=peak)),flush=True)
    return 0 if report['passed'] else 1


if __name__=='__main__':raise SystemExit(main())

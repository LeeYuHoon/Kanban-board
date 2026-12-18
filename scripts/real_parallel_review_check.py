"""Actual Claude/Codex parallel test analysis and review in an isolated repository."""
import argparse
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from kanban import collaboration as c, executions as r, workflows as w
from kanban.store import Store


POPUP = """<!doctype html><meta name="viewport" content="width=device-width">
<title>Demo</title><style>button{padding:16px}</style><h1>Demo</h1>
<button aria-haspopup="dialog" onclick="document.querySelector('dialog').showModal()">Open</button>
<dialog><button onclick="this.closest('dialog').close()">Close</button></dialog>"""


def popup_result(state, groups, project):
    check = state.get('followup', {})
    observations = check.get('observations', [])
    steps = observations[0].get('steps', []) if observations else []
    reviewed = [g for g in groups if g['stage']=='review']
    passed = (len(steps)==4 and steps[1]['action']=='Esc'
              and all('닫힘 · 포커스 열기 버튼' in steps[i]['result'] for i in (1,3))
              and reviewed and '닫힘 · 포커스 열기 버튼' in reviewed[-1]['context']
              and (project/'index.html').read_text()==POPUP and not state.get('confirmations'))
    return dict(passed=bool(passed), observations=observations)


def main():
    parser=argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--night',action='store_true',help='Check a scheduled autonomous plan and criterion evidence')
    parser.add_argument('--popup',action='store_true',help='Run night mode with a scripted unverified popup question before parallel review')
    args=parser.parse_args()
    popup=args.popup
    night=args.night or popup
    class Catalog:
        def snapshot(self):return {'tools':{tool:{'models':[{'value':'','efforts':['medium']}]} for tool in ('claude','codex')}}
    with tempfile.TemporaryDirectory(prefix='kanban-real-parallel-') as temporary:
        root=Path(temporary);project=root/'project';project.mkdir()
        for args in [('init',),('config','user.name','Acceptance'),('config','user.email','acceptance@example.invalid')]:r.git(project,*args)
        (project/'app.py').write_text('ANSWER=0\n')
        (project/'test_app.py').write_text('import unittest\nfrom app import ANSWER\nclass Check(unittest.TestCase):\n def test_answer(self): self.assertEqual(ANSWER,42)\n')
        if popup:
            (project/'index.html').write_text(POPUP)
        r.git(project,'add','.');r.git(project,'commit','-m','fixture')
        store=Store(root/'state/db.sqlite3');board=store.create_board('Parallel acceptance',str(project))
        roles={role:dict(tool='codex',model='',effort='medium') for role in c.ROLES}
        for role in ('test','review'):roles[role]['additional']=[dict(tool='claude',model='',effort='medium')]
        task=c.create(store,dict(id=uuid.uuid4().hex,board_id=board['id'],title='Parallel review acceptance',goal='Change only app.py so ANSWER equals 42. Existing test_app.py must pass unchanged. No other feature or refactoring is required. During test and review, assess this exact goal read-only and return the requested JSON result.',roles=roles))
        runner=r.Manager(store,Catalog());runner.configure(dict(parallelism=2));engine=w.Engine(store,runner)
        peak=0;previous=None
        try:
            request=dict(id=uuid.uuid4().hex,revision=1,validation=['python3','-m','unittest','test_app'],max_retries=1,max_runs=20,max_seconds=1800)
            if night:
                from kanban import automation
                automation.memory(store,task['id'],dict(text='Use only the standard library.'))
                request['automation']=dict(mode='night',start_at=int(time.time())+3,memory=True,criteria=['app.py defines ANSWER as 42'])
            if popup:
                request['browser']=dict(paths=['/index.html'],command=None)
            injected=False
            state=engine.create(task['id'],request)
            deadline=time.monotonic()+600
            while time.monotonic()<deadline:
                engine.tick(state['id']);state=w.detail(store,state['id'])
                with store.connect() as db:peak=max(peak,db.execute("SELECT count(*) FROM workspace_runs WHERE flow_id=? AND status IN ('preparing','running')",(state['id'],)).fetchone()[0])
                if (popup and not injected and state['stage']=='review' and state['status']=='running'
                        and not state.get('parallel_group') and not state.get('followup')):
                    injected=True
                    question=dict(item='팝업 닫기',reason='Esc 후 포커스 기록 없음',how='다시 열어 닫기 버튼도 확인')
                    engine.await_check(state,dict(unverified=[question]))
                marker=(state['stage'],state['status'])
                if marker!=previous:print(json.dumps(dict(stage=marker[0],status=marker[1])),flush=True);previous=marker
                if state['status']=='awaiting_plan' and not night:state=engine.plan(state['id'],dict(revision=state['plan_revision'],text=state['plan'],approve=True))
                if state['status'] not in w.ACTIVE:break
                time.sleep(.2)
            groups=[*state.get('review_history',[]),*([state['parallel_group']] if state.get('parallel_group') else [])]
            report=dict(actual_models=True,status=state['status'],error=state.get('error'),peak_concurrent=peak,source_unchanged=(project/'app.py').read_text()=='ANSWER=0\n',groups=[])
            for group in groups:
                report['groups'].append(dict(stage=group['stage'],round=group['round'],digest=group['digest'],members=[dict(host=m['assignment']['tool'],status=m['status'],result=m.get('result')) for m in group['members']],result=group.get('result')))
            report['passed']=state['status']=='awaiting_approval' and peak==2 and report['source_unchanged'] and all(any(g['stage']==stage and g.get('result',{}).get('approved') for g in report['groups']) for stage in ('test','review'))
            if night:
                report.update(usage=w.listing(store,task['id'])[0]['usage'],events=state['automation']['events'],
                              checks=state.get('review',{}).get('checks',[]))
                report['passed']=bool(report['passed'] and len(report['checks'])==1 and not automation.ready(state)
                                      and state['plan_versions'][0]['source']=='automatic')
            if popup:
                report['popup']=dict(popup_result(state,groups,project),injected=injected)
                report['passed']=report['passed'] and report['popup']['passed']
        finally:engine.stop();runner.stop()
    name='real-night-check.json' if night else 'real-parallel-review-check.json'
    if popup:
        name='real-night-popup-check.json'
    target=Path(__file__).resolve().parents[1]/'.local'/name
    target.write_text(json.dumps(report,ensure_ascii=False,indent=2));print(json.dumps(dict(passed=report['passed'],peak=peak)),flush=True)
    return 0 if report['passed'] else 1


if __name__=='__main__':raise SystemExit(main())

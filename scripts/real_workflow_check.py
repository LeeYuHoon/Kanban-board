"""Explicit real-provider acceptance with a deliberate fixture fault and guarded apply.
May consume model quota. Only a temporary QA repository is modified.
"""
import copy
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from scripts.real_policy_check import Defaults
from kanban import collaboration as c, executions as runs, policies, workflows
from kanban.store import Store

def main():
    report={'actual_models':True,'fault_injected':False,'attempts':[]}
    with tempfile.TemporaryDirectory(prefix='kanban-real-workflow-') as temp:
        root=Path(temp);project=root/'project';project.mkdir()
        (project/'greeting.txt').write_text('hello\n')
        (project/'test_greeting.py').write_text("import unittest\nfrom pathlib import Path\nclass GreetingTest(unittest.TestCase):\n def test_greeting(self):\n  self.assertEqual(Path('greeting.txt').read_text(), 'hello workspace\\n')\n")
        (project/'AGENTS.md').write_text('greeting.txt만 수정합니다. test_greeting.py는 수정하지 않습니다. 커밋·푸시·외부 연결을 수행하지 않습니다.\n')
        store=Store(root/'state/db.sqlite3');board=store.create_board('Real workflow QA',str(project))
        draft=policies.preview(store,board['id']);policy=policies.approve(store,dict(draft_id=draft['id'],body=draft['body'],acknowledged=True))
        task=c.create(store,dict(id=uuid.uuid4().hex,board_id=board['id'],title='실제 자동 협업 검증',goal='greeting.txt를 hello workspace와 마지막 줄바꿈 하나로 바꾸세요. test_greeting.py는 기존 요구사항이며 수정하지 마세요. 관련 테스트 결과로 성공을 확인하세요.',roles=copy.deepcopy(c.DEFAULT_ROLES)))
        runner=runs.Manager(store,Defaults());engine=workflows.Engine(store,runner)
        flow=engine.create(task['id'],dict(id=uuid.uuid4().hex,revision=1,validation=['python3','-m','unittest','test_greeting'],max_retries=1,max_seconds=420,max_runs=10))
        seen=set();deadline=time.monotonic()+480
        try:
            while time.monotonic()<deadline:
                flow=workflows.detail(store,flow['id'])
                if flow['current_run']:
                    run=runs.detail(store,flow['current_run'])
                    if run['status'] not in runs.ACTIVE and run['id'] not in runner.children:
                        if run['id'] not in seen:
                            seen.add(run['id']);item=dict(stage=flow['stage'],tool=run['tool'],status=run['status']);report['attempts'].append(item);print(json.dumps(item),flush=True)
                        if flow['stage']=='code' and run['status']=='succeeded' and not report['fault_injected']:
                            # Intentional test-fixture corruption before the engine captures the implementation digest.
                            (Path(run['workspace'])/'greeting.txt').write_text('BROKEN FIXTURE\n');report['fault_injected']=True
                if flow['status']=='awaiting_plan':
                    # The harness approves only the predeclared one-file fixture task.
                    engine.plan(flow['id'],dict(revision=flow['plan_revision'],text='greeting.txt 한 파일만 hello workspace와 줄바꿈 하나로 수정한다. 기존 test_greeting.py 검증을 통과해야 한다. 테스트 파일을 변경하지 않는다.',approve=True))
                elif flow['status']=='awaiting_approval':
                    evidence=engine.diff(flow['id']);report['unchanged_before_apply']=(project/'greeting.txt').read_text()=='hello\n'
                    if not report['unchanged_before_apply'] or 'test_greeting.py' in evidence['patch']:raise ValueError('Fixture source or protected test changed')
                    applied=engine.apply(flow['id'],{'digest':evidence['digest']});report['status']=applied['status'];break
                elif flow['status'] not in workflows.ACTIVE and flow['status']!='awaiting_plan':
                    report.update(status=flow['status'],error=flow.get('error'));break
                engine.tick(flow['id']);time.sleep(.2)
            else:report['status']='deadline';engine.pause(flow['id'],cancel=True)
            report['content_valid']=(project/'greeting.txt').read_text()=='hello workspace\n'
            snapshots=[json.loads(runs.detail(store,a['run_id'])['policy_snapshot']).get('sha256') for a in flow['attempts']]
            report['same_policy_hash']=all(value==policy['sha256'] for value in snapshots)
            final=workflows.detail(store,flow['id'])
            report['attempts']=[dict(stage=a['stage'],tool=runs.detail(store,a['run_id'])['tool'],status=runs.detail(store,a['run_id'])['status']) for a in final['attempts']]
            report['validation_failed_then_passed']=[a['status'] for a in report['attempts'] if a['stage']=='validate']==['failed','succeeded']
        finally:engine.stop();runner.stop()
    output=Path(__file__).resolve().parents[1]/'.local/real-workflow-check.json';output.write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps({k:v for k,v in report.items() if k!='attempts'},ensure_ascii=False),flush=True)
    return 0 if report.get('status')=='applied' and report['validation_failed_then_passed'] and report['content_valid'] and report['same_policy_hash'] else 1
if __name__=='__main__':raise SystemExit(main())

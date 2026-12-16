"""Exercise preparation and design with local Ollama in an isolated project."""
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from kanban import collaboration as c, executions as runs, policies, workflows
from kanban.model_catalog import ollama_models
from kanban.store import Store

def main():
    catalog=ollama_models()
    model=next(m for m in catalog['models'] if m['value']=='qwen3:4b')
    class Catalog:
        def snapshot(self):return {'tools':{'ollama':catalog}}
    report={'model':model['value']}
    with tempfile.TemporaryDirectory(prefix='kanban-preparation-') as folder:
        root=Path(folder);project=root/'project';project.mkdir()
        (project/'app.py').write_text('ANSWER=0\n')
        (project/'AGENTS.md').write_text('Preserve existing tests. Inspect app.py and test_app.py before proposing changes. Do not implement until the plan is approved.\n')
        (project/'test_app.py').write_text('import unittest\nfrom app import ANSWER\nclass Test(unittest.TestCase):\n def test_answer(self):self.assertEqual(ANSWER,42)\n')
        store=Store(root/'state/db.sqlite3');board=store.create_board('Preparation acceptance',str(project))
        preview=policies.preview(store,board['id'])
        policies.approve(store,dict(draft_id=preview['id'],body=preview['body'],acknowledged=True))
        roles={role:dict(tool='ollama',model=model['value'],effort='off' if 'off' in model['efforts'] else model['efforts'][0]) for role in c.ROLES}
        task=c.create(store,dict(id=uuid.uuid4().hex,board_id=board['id'],title='Fix answer',goal='Read app.py and test_app.py. Change ANSWER to 42 and preserve the existing test. No UI, database or deployment changes.',roles=roles))
        runner=runs.Manager(store,Catalog());engine=workflows.Engine(store,runner)
        try:
            flow=engine.create(task['id'],dict(id=uuid.uuid4().hex,revision=1,preparation=True,validation=['python3','-m','unittest','test_app'],max_retries=0))
            deadline=time.monotonic()+300;last=None
            while time.monotonic()<deadline:
                engine.tick(flow['id']);flow=workflows.detail(store,flow['id'])
                marker=(flow['stage'],flow['status'])
                if marker!=last:print(json.dumps({'stage':marker[0],'status':marker[1]},ensure_ascii=False),flush=True);last=marker
                if flow['status'] not in workflows.ACTIVE:break
                time.sleep(.25)
            report.update(status=flow['status'],error=flow.get('error'),preparation=flow.get('preparation'),stages=[a['stage'] for a in flow['attempts']],original_unchanged=(project/'app.py').read_text()=='ANSWER=0\n')
            report['passed']=flow['status']=='awaiting_plan' and bool(flow.get('preparation')) and report['stages']==['preparation','plan'] and report['original_unchanged']
        finally:engine.stop();runner.stop()
    path=Path(__file__).resolve().parents[1]/'.local/real-preparation-check.json';path.parent.mkdir(exist_ok=True);path.write_text(json.dumps(report,ensure_ascii=False,indent=2))
    print(json.dumps({'passed':report['passed'],'report':str(path)}),flush=True)
    return 0 if report['passed'] else 1
if __name__=='__main__':raise SystemExit(main())

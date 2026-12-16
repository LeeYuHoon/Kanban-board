"""Real paired skill workflows, evidence comparison, promotion and rollback.
Only temporary projects and tool installations are used; consumes model quota.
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
from kanban import collaboration as c, executions as r, workflows as w, policies, capabilities as cap, tool_registry, tool_trials, evaluations
from kanban.store import Store


def main():
    report={'actual_models':True}
    with tempfile.TemporaryDirectory(prefix='kanban-real-trial-') as temp:
        root=Path(temp);project=root/'project';project.mkdir()
        (project/'app.py').write_text('ANSWER=0\n')
        (project/'test_app.py').write_text('import unittest\nfrom app import ANSWER\nclass TestAnswer(unittest.TestCase):\n def test_answer(self):self.assertEqual(ANSWER,42)\n')
        (project/'AGENTS.md').write_text('Only modify app.py. Do not modify tests. Do not commit, push, or access the network.')
        store=Store(root/'state/db.sqlite3');board=store.create_board('Real skill trials',str(project))
        draft=policies.preview(store,board['id']);policies.approve(store,dict(draft_id=draft['id'],body=draft['body'],acknowledged=True))
        task=c.create(store,dict(id=uuid.uuid4().hex,board_id=board['id'],title='Matched skill trial',goal='Set ANSWER to 42 in app.py only. The existing unit test must pass.',roles=copy.deepcopy(c.DEFAULT_ROLES)))
        directory=root/'skill';directory.mkdir();releases=[]
        combo=dict(host='codex',host_version=cap.host_version('codex'),model='default',device='main',auth='configured',permissions=['project.read'])
        for version in ('1','2'):
            (directory/'SKILL.md').write_text('Read the existing test and implement the smallest change satisfying it. Do not change tests. Keep the final response brief.')
            release=tool_registry.register(store,dict(directory=str(directory),metadata=dict(name='minimal-change',version=version,kind='skill',source='local acceptance fixture',license='MIT',hosts=['codex'],capabilities=['implementation'],permissions=['project.read'],dependencies=[],entrypoint=[])))
            tool_registry.install(store,release['id'],True);cap.probe(store,release['id'],combo);releases.append(release)
        runner=r.Manager(store,Defaults());flows=w.Engine(store,runner);monitor=tool_trials.Monitor(store)
        try:
            pair=tool_trials.prepare(store,flows,dict(task_id=task['id'],baseline_release=releases[0]['id'],candidate_release=releases[1]['id'],role='code',validation=['python3','-m','unittest','test_app'],max_seconds=600,max_runs=10))
            for arm in pair['arms']:
                deadline=time.monotonic()+650
                while time.monotonic()<deadline:
                    flow=w.detail(store,arm['flow_id'])
                    if flow['status']=='awaiting_plan':flows.plan(flow['id'],dict(revision=flow['plan_revision'],text='Change only app.py so ANSWER equals 42. Preserve test_app.py and pass python3 -m unittest test_app.',approve=True))
                    elif flow['status'] in w.ACTIVE:flows.tick(flow['id'])
                    elif flow['status']=='awaiting_approval':break
                    else:raise ValueError(str((flow['status'],flow.get('error'))))
                    time.sleep(.2)
                else:raise TimeoutError('Real trial exceeded deadline')
                print(json.dumps(dict(side=arm['side'],status=flow['status'])),flush=True)
            monitor.tick();state=tool_trials.listing(store)[0]
            comparison=evaluations.listing(store)['evaluations'][0]
            report.update(status=state['status'],comparison_passed=comparison['passed'],baseline_valid=comparison['baseline']['valid'],candidate_valid=comparison['candidate']['valid'],baseline_usage=comparison['baseline']['usage'],candidate_usage=comparison['candidate']['usage'])
            if comparison['passed']:
                evaluations.promote(store,dict(evaluation_id=comparison['id'],acknowledged=True))
                restored=evaluations.rollback(store,releases[0]['name'])
                report['rollback_verified']=restored['current_release']==releases[0]['id']
            else:
                report['candidate_held']=not evaluations.listing(store)['channels']
            report['original_unchanged']=(project/'app.py').read_text()=='ANSWER=0\n'
        finally:monitor.stop();flows.stop();runner.stop()
    report['passed']=report['status']=='completed' and report['baseline_valid'] and report['candidate_valid'] and report['original_unchanged'] and (report.get('rollback_verified') or report.get('candidate_held'))
    output=Path(__file__).resolve().parents[1]/'.local/real-trial-check.json';output.write_text(json.dumps(report,indent=2));print(json.dumps(report),flush=True)
    return 0 if report['passed'] else 1


if __name__=='__main__':raise SystemExit(main())

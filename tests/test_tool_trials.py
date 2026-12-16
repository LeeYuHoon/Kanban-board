import json
import unittest
from kanban import tool_trials as t, tool_registry as r, capabilities as cap, collaboration as c, workflows as w
from tests.test_evaluations import EvaluationWorkflowTests as Fixture


class TrialTests(unittest.TestCase):
    setUp=Fixture.setUp
    ex=Fixture.ex
    wf=Fixture.wf
    task=Fixture.task
    complete_flow=Fixture.complete_flow

    def ready(self):
        task=self.task(goal='Set ANSWER to 42')
        roles={role:dict(tool='codex',model='qa',effort='medium') for role in c.ROLES}
        with self.store.connect() as db:db.execute('UPDATE collaboration_tasks SET roles=? WHERE id=?',(json.dumps(roles),task['id']))
        source=self.root/'skill';source.mkdir();releases=[]
        for version in ('1','2'):
            (source/'SKILL.md').write_text('Review answer. Version '+version)
            metadata=dict(name='review',version=version,kind='skill',source='local QA',license='MIT',hosts=['codex'],capabilities=['review'],permissions=['project.read'],dependencies=[],entrypoint=[])
            release=r.register(self.store,dict(directory=str(source),metadata=metadata));r.install(self.store,release['id'],True);releases.append(release)
            combo=dict(host='codex',host_version='qa',model='qa',device='main',auth='configured',permissions=['project.read'])
            cap.probe(self.store,release['id'],combo)
        return dict(task_id=task['id'],baseline_release=releases[0]['id'],candidate_release=releases[1]['id'],role='review',validation=['python3','-m','unittest','test_app'],max_seconds=120,max_runs=10)

    def test_two_isolated_workflows_compare_without_source_apply(self):
        pair=t.prepare(self.store,self.engine,self.ready())
        self.assertEqual(len(pair['arms']),2)
        for arm in pair['arms']:
            result=self.complete_flow(w.detail(self.store,arm['flow_id']))
            self.assertEqual(result['status'],'awaiting_approval',result.get('error'))
        monitor=t.Monitor(self.store);monitor.tick();monitor.tick()
        result=t.listing(self.store)[0];self.assertEqual(result['status'],'completed')
        from kanban import evaluations
        comparisons=evaluations.listing(self.store)['evaluations'];self.assertEqual(len(comparisons),1)
        self.assertEqual(comparisons[0]['baseline']['base_commit'],comparisons[0]['candidate']['base_commit'])
        self.assertEqual((self.project/'app.py').read_text(),'ANSWER=0\n')

    def test_unverified_version_rejected_before_worktree_creation(self):
        data=self.ready();r.install(self.store,data['candidate_release'],False)
        with self.assertRaises(ValueError):t.prepare(self.store,self.engine,data)
        self.assertEqual(t.listing(self.store),[])

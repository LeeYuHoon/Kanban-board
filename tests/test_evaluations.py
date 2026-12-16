import copy
import unittest
from unittest.mock import patch
from kanban import evaluations as e, tool_registry as r
from tests import test_tool_registry as fixtures

class EvaluationTests(unittest.TestCase):
    setUp=fixtures.ToolTests.setUp
    register=fixtures.ToolTests.register
    def pair(self,permissions=None):
        baseline=self.register();r.install(self.store,baseline['id'],True)
        self.metadata['version']='2.0'
        if permissions is not None:self.metadata['permissions']=permissions
        (self.source/'SKILL.md').write_text('Review accessibility with more specific keyboard checks.')
        candidate=self.register()
        def evidence(identifier):return dict(flow_id='base' if identifier==baseline['id'] else 'candidate',release_id=identifier,task_id='task',goal='same fixture',base_commit='same commit',roles={'review':'codex'},validation=['python3','test.py'],policy_sha256='same policy',valid=True,retries=0,seconds=5,usage=None,quality=1,selection={'combination':self.combo})
        self.evidence={identifier:evidence(identifier) for identifier in (baseline['id'],candidate['id'])}
        return baseline,candidate
    def mock_evidence(self,store,flow,release):return copy.deepcopy(self.evidence[release])
    def compare(self,baseline,candidate):return e.compare(self.store,dict(baseline_flow='base',candidate_flow='candidate',baseline_release=baseline['id'],candidate_release=candidate['id']))
    def test_promotion_and_real_bundle_rollback(self):
        baseline,candidate=self.pair()
        with patch.object(e,'evidence',side_effect=self.mock_evidence):
            comparison=self.compare(baseline,candidate);self.assertTrue(comparison['passed'])
            e.promote(self.store,dict(evaluation_id=comparison['id'],acknowledged=True))
        installed={t['id']:t['enabled'] for t in r.listing(self.store)}
        self.assertTrue(installed[candidate['id']]);self.assertFalse(installed[baseline['id']])
        restored=e.rollback(self.store,baseline['name']);self.assertEqual(restored['current_release'],baseline['id'])
        self.assertEqual((r.verify(self.store,baseline)/'SKILL.md').read_text(),'Review accessibility and report findings.')
    def test_failure_retains_current_version(self):
        baseline,candidate=self.pair();self.evidence[candidate['id']]['valid']=False
        with patch.object(e,'evidence',side_effect=self.mock_evidence):
            comparison=self.compare(baseline,candidate);self.assertFalse(comparison['passed'])
            with self.assertRaises(ValueError):e.promote(self.store,dict(evaluation_id=comparison['id'],acknowledged=True))
        self.assertTrue(next(t for t in r.listing(self.store) if t['id']==baseline['id'])['enabled'])
    def test_permission_expansion_not_promoted(self):
        baseline,candidate=self.pair(['project.read','network'])
        with patch.object(e,'evidence',side_effect=self.mock_evidence):
            comparison=self.compare(baseline,candidate)
            with self.assertRaises(ValueError):e.promote(self.store,dict(evaluation_id=comparison['id'],acknowledged=True))
    def test_different_conditions_fail_comparison(self):
        baseline,candidate=self.pair();self.evidence[candidate['id']]['base_commit']='different'
        with patch.object(e,'evidence',side_effect=self.mock_evidence):self.assertFalse(self.compare(baseline,candidate)['passed'])
    def test_auto_update_requires_measured_budget(self):
        baseline,candidate=self.pair();e.configure_updates(self.store,dict(name=baseline['name'],source=baseline['source'],automatic=True,max_tokens=100))
        with patch.object(e,'evidence',side_effect=self.mock_evidence):
            comparison=self.compare(baseline,candidate);self.assertNotIn('promotion',comparison)
            self.evidence[candidate['id']]['usage']=50
            comparison=self.compare(baseline,candidate);self.assertEqual(comparison['promotion']['current_release'],candidate['id'])
    def test_tampered_previous_bundle_cannot_restore(self):
        baseline,candidate=self.pair()
        with patch.object(e,'evidence',side_effect=self.mock_evidence):
            comparison=self.compare(baseline,candidate);e.promote(self.store,dict(evaluation_id=comparison['id'],acknowledged=True))
        (r.verify(self.store,baseline)/'SKILL.md').write_text('tampered')
        with self.assertRaises(ValueError):e.rollback(self.store,baseline['name'])

class EvaluationWorkflowTests(unittest.TestCase):
    from tests import test_workflows as wf
    from tests import test_executions as ex
    task=ex.ExecutionTests.task
    start=ex.ExecutionTests.start
    wait=ex.ExecutionTests.wait
    flow=wf.WorkflowTests.flow
    complete_flow=wf.WorkflowTests.complete_flow
    def setUp(self):
        import sys
        from kanban import workflows, executions
        self.ex.ExecutionTests.setUp(self)
        for name in ('claude','codex'):(self.bin/name).write_text('#!'+sys.executable+'\n'+self.wf.FLOW_FAKE)
        (self.project/'app.py').write_text('ANSWER=0\n');(self.project/'test_app.py').write_text('import unittest\nfrom app import ANSWER\nclass Check(unittest.TestCase):\n def test_answer(self): self.assertEqual(ANSWER,42)\n')
        executions.git(self.project,'add','.');executions.git(self.project,'commit','-m','evaluation fixture')
        self.engine=workflows.Engine(self.store,self.manager);self.addCleanup(self.engine.stop)
        from kanban import capabilities
        version_patch=patch.object(capabilities,'host_version',return_value='qa');version_patch.start();self.addCleanup(version_patch.stop)
    def test_completed_workflow_is_required_as_evidence(self):
        from kanban import capabilities as cap, task_routing as routing
        source=self.root/'skill';source.mkdir();(source/'SKILL.md').write_text('TOOL_V1: Review the answer against test_app.py.')
        metadata=dict(name='review',version='1',kind='skill',source='local QA',license='MIT',hosts=['codex'],capabilities=['review'],permissions=['project.read'],dependencies=[],entrypoint=[])
        release=r.register(self.store,dict(directory=str(source),metadata=metadata));r.install(self.store,release['id'],True)
        combo=dict(host='codex',host_version='qa',model='qa',device='main',auth='configured',permissions=['project.read'])
        cap.check_metadata(self.store,release['id'],combo);cap.probe(self.store,release['id'],combo)
        task,flow,_=self.flow()
        routing.configure(self.store,dict(task_id=task['id'],required=[dict(role='review',capability='review')],preference='quality',combinations={'review':combo},allow_delegation=False,trial=True))
        finished=self.complete_flow(flow);self.assertEqual(finished['status'],'awaiting_approval')
        evidence=e.evidence(self.store,flow['id'],release['id']);self.assertTrue(evidence['valid']);self.assertEqual(evidence['quality'],1)
        self.assertEqual((self.project/'app.py').read_text(),'ANSWER=0\n')

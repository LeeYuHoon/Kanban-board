import copy
import json
import unittest
import uuid
from kanban import task_routing as routing, capabilities, collaboration as c, tool_registry
from tests import test_tool_registry as fixtures

class RoutingTests(unittest.TestCase):
    setUp=fixtures.ToolTests.setUp
    register=fixtures.ToolTests.register
    def request(self):
        board=self.store.create_board('QA',str(self.source))
        roles=copy.deepcopy(c.DEFAULT_ROLES)
        for item in roles.values():item.update(tool='codex',model='qa',effort='medium')
        task=c.create(self.store,dict(id=uuid.uuid4().hex,board_id=board['id'],title='QA',goal='Check keyboard',roles=roles))
        return dict(task_id=task['id'],required=[dict(role='review',capability='a11y')],preference='quality',combinations={'review':self.combo},allow_delegation=False,trial=False)
    def ready(self):
        tool=self.register();tool_registry.install(self.store,tool['id'],True)
        capabilities.check_metadata(self.store,tool['id'],self.combo);capabilities.probe(self.store,tool['id'],self.combo)
        return tool
    def test_unverified_task_does_not_become_supported(self):
        self.ready();request=self.request();result=routing.preview(self.store,request)
        self.assertFalse(result['ready']);self.assertTrue(result['waiting'])
        with self.assertRaises(ValueError):routing.configure(self.store,request)
        request['trial']=True;self.assertTrue(routing.preview(self.store,request)['ready'])
    def test_exact_combo_and_permissions_are_required(self):
        self.ready();request=self.request();request['trial']=True;request['combinations']['review']=dict(self.combo,model='other')
        with self.assertRaises(ValueError):routing.preview(self.store,request)
    def test_delegation_is_explicit_and_explained(self):
        self.ready();request=self.request();request.update(trial=True,combinations={'test':self.combo})
        self.assertFalse(routing.preview(self.store,request)['ready'])
        request['allow_delegation']=True;result=routing.preview(self.store,request)
        self.assertTrue(result['ready']);self.assertEqual(result['selections'][0]['requested_role'],'review');self.assertEqual(result['selections'][0]['role'],'test')
        self.assertIn('위임',result['selections'][0]['reason'])
    def test_fixed_body_and_model_handoff_guard(self):
        tool=self.ready();request=self.request();request['trial']=True;manifest=routing.configure(self.store,request)
        (self.source/'SKILL.md').write_text('changed upstream')
        self.assertNotIn('changed upstream',routing.prompt(routing.get(self.store,request['task_id']),'review'))
        with self.store.connect() as db:
            saved=routing.for_run(db,request['task_id'],'review',dict(tool='codex',model='qa'),True)
            self.assertEqual(saved,manifest)
            with self.assertRaises(ValueError):routing.for_run(db,request['task_id'],'review',dict(tool='claude',model='qa'),True)
        tool_registry.install(self.store,tool['id'],False)
        with self.store.connect() as db:
            with self.assertRaises(ValueError):routing.for_run(db,request['task_id'],'review',dict(tool='codex',model='qa'),True)
            self.assertEqual(routing.for_run(db,request['task_id'],'review',dict(tool='codex',model='qa'),False),manifest)
    def test_quality_ranking_with_verified_evidence(self):
        tool=self.ready();capabilities.record(self.store,tool['id'],self.combo,'task','passed',json.dumps({'metrics':{'quality':1,'seconds':4,'cost':0}}))
        result=routing.configure(self.store,self.request());self.assertTrue(result['ready']);self.assertTrue(result['selections'][0]['task_verified'])
    def test_conflicting_versions_do_not_load_into_one_role(self):
        self.ready()
        self.metadata.update(version='2.0',capabilities=['keyboard'])
        (self.source/'SKILL.md').write_text('Different version with keyboard guidance.')
        self.ready()
        request=self.request();request['trial']=True
        request['required'].append(dict(role='review',capability='keyboard'))
        result=routing.preview(self.store,request)
        self.assertFalse(result['ready'])
        self.assertEqual(len(result['waiting']),2)
        self.assertEqual(result['selections'],[])
        with self.assertRaises(ValueError):routing.configure(self.store,request)
    def test_one_version_serves_multiple_capabilities_once(self):
        self.metadata['capabilities']=['a11y','keyboard'];self.ready()
        request=self.request();request['trial']=True
        request['required'].append(dict(role='review',capability='keyboard'))
        result=routing.configure(self.store,request)
        self.assertTrue(result['ready'])
        self.assertEqual(len(result['selections']),1)
        self.assertEqual(len(result['required']),2)

import json
import unittest
from unittest.mock import patch
from kanban import preparation_tools as p, capabilities, task_routing
from tests import test_task_routing as fixtures

class PreparationToolTests(unittest.TestCase):
    setUp=fixtures.RoutingTests.setUp
    register=fixtures.RoutingTests.register
    request=fixtures.RoutingTests.request
    ready=fixtures.RoutingTests.ready

    def context(self):
        request=self.request()
        assignments={stage:dict(tool='codex',model='qa',effort='medium') for stage in ('plan','code','test','review')}
        need=dict(role='review',capability='a11y',reason='Check keyboard interactions',required=True)
        return request,assignments,need

    def test_verified_selection_is_frozen_without_overwriting_task_settings(self):
        tool=self.ready();capabilities.record(self.store,tool['id'],self.combo,'task','passed','Verified')
        request,roles,need=self.context()
        inventory=p.inventory(self.store,request['task_id'],roles)
        result=p.select(self.store,request['task_id'],1,roles,[need],inventory)
        self.assertFalse(result['waiting'])
        self.assertEqual(result['manifest']['selections'][0]['release_id'],tool['id'])
        self.assertIsNone(task_routing.get(self.store,request['task_id']))
        with self.store.connect() as db:
            task_routing.validate_document(db,result['manifest'],request['task_id'],'review',roles['review'],True)
            with self.assertRaises(ValueError):task_routing.validate_document(db,result['manifest'],request['task_id'],'review',dict(tool='claude',model='qa'),True)

    def test_unverified_or_expanded_permissions_are_not_automatic(self):
        self.ready();request,roles,need=self.context()
        self.assertEqual(p.inventory(self.store,request['task_id'],roles),[])
        result=p.select(self.store,request['task_id'],1,roles,[need],[])
        self.assertFalse(result['manifest']['ready'])
        need['required']=False
        result=p.select(self.store,request['task_id'],1,roles,[need],[])
        self.assertTrue(result['manifest']['ready'])
        self.assertEqual(result['decisions'][0]['status'],'builtin_fallback')
        tool=self.register()
        combo=dict(self.combo,permissions=['project.read','network'])
        for stage in ('metadata','connection','task'):capabilities.record(self.store,tool['id'],combo,stage,'passed','Verified')
        self.assertEqual(p.inventory(self.store,request['task_id'],roles),[])

    def test_disabled_after_analysis_is_not_used(self):
        from kanban import tool_registry
        tool=self.ready();capabilities.record(self.store,tool['id'],self.combo,'task','passed','Verified')
        request,roles,need=self.context();inventory=p.inventory(self.store,request['task_id'],roles)
        tool_registry.install(self.store,tool['id'],False)
        result=p.select(self.store,request['task_id'],1,roles,[need],inventory)
        self.assertEqual(result['decisions'][0]['status'],'required_unavailable')

    def test_manual_manifest_is_preserved(self):
        self.ready();request,roles,need=self.context();request['trial']=True
        manual=task_routing.configure(self.store,request)
        result=p.select(self.store,request['task_id'],1,roles,[],[])
        self.assertTrue(result['manual_preserved'])
        self.assertEqual(result['manifest']['selections'],manual['selections'])
        self.assertEqual(task_routing.get(self.store,request['task_id']),manual)

    def test_model_claim_is_not_mcp_usage_evidence(self):
        class DB:
            def __enter__(self):return self
            def __exit__(self,*args):pass
            def execute(self,*args):return self.rows
        db=DB();release='abcdefghijklmno';server='tool_'+release[:12]
        db.rows=[dict(text=json.dumps(dict(type='item.completed',item=dict(type='agent_message',text='I used '+server)))+'\n')]
        with patch.object(self.store,'connect',return_value=db):
            self.assertFalse(p.observed_call(self.store,'run',release))
            for event in [dict(type='item.completed',item=dict(type='tool_call',name=server+'_0')),dict(type='item.completed',item=dict(type='mcp_tool_call',server=server)),dict(type='assistant',message=dict(content=[dict(type='tool_use',name='mcp__'+server+'__read')]))]:
                raw=json.dumps(event)+'\n';db.rows=[dict(text=raw[:20]),dict(text=raw[20:])]
                self.assertTrue(p.observed_call(self.store,'run',release))

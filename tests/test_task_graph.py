import copy
import json
from pathlib import Path
import sys
import time
import unittest
from unittest.mock import patch
from kanban import task_graph as g, workflows as w, executions as r, collaboration as c
from tests import test_executions as fixtures

FAKE=r'''
import sys,pathlib,json
prompt=sys.stdin.read()
if '구현 담당' in prompt:
 if 'NODE_A' in prompt:pathlib.Path('a.txt').write_text('20')
 if 'NODE_B' in prompt:pathlib.Path('b.txt').write_text('22' if 'FIX_B' in prompt else '21')
text=json.dumps({'approved':True,'summary':'review passed'}) if '검수 결과를 JSON' in prompt else 'scoped plan'
if '--print' in sys.argv:
 print(json.dumps({'type':'result','subtype':'success','result':text}))
else:
 print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':text}}));print(json.dumps({'type':'turn.completed'}))
'''
class IntegrationReviewTests(unittest.TestCase):
    def test_low_findings_can_be_left_for_the_user(self):
        result = dict(approved=True, summary='Minor wording', findings=[dict(severity='low')])
        self.assertEqual(g.integration_review(json.dumps(result)), result)

    def test_incomplete_or_contradictory_approval_is_blocked(self):
        for changes in (dict(approved=1), dict(summary=None), dict(verdict='unverified'),
                        dict(unverified=['missing check']), dict(findings=[dict(severity='medium')]),
                        dict(findings=[dict(severity='high')]), dict(findings=None)):
            with self.subTest(changes=changes), self.assertRaises(ValueError):
                g.integration_review(json.dumps(dict(dict(approved=True, summary='ok'), **changes)))


class GraphTests(unittest.TestCase):
    setUpBase=fixtures.ExecutionTests.setUp
    task=fixtures.ExecutionTests.task
    def setUp(self):
        self.setUpBase();self.manager.configure({'parallelism':2})
        for name in ('claude','codex'):(self.bin/name).write_text('#!'+sys.executable+'\n'+FAKE)
        for name in ('a.txt','b.txt'):(self.project/name).write_text('0')
        r.git(self.project,'add','.');r.git(self.project,'commit','-m','graph fixture')
        self.flows=w.Engine(self.store,self.manager);self.addCleanup(self.flows.stop)
        self.graphs=g.Engine(self.store,self.manager,self.flows);self.addCleanup(self.graphs.stop)
        self.root_task=self.task()
        roles={role:dict(tool='codex',model='qa',effort='medium') for role in c.ROLES}
        with self.store.connect() as db:db.execute('UPDATE collaboration_tasks SET roles=? WHERE id=?',(json.dumps(roles),self.root_task['id']))
    def data(self):
        return dict(task_id=self.root_task['id'],nodes=[dict(id='a',title='A',goal='NODE_A',files=['a.txt'],depends_on=[],validation=['python3','-c',"assert int(open('a.txt').read())>0"]),dict(id='b',title='B',goal='NODE_B',files=['b.txt'],depends_on=[],validation=['python3','-c',"assert int(open('b.txt').read())>0"])],validation=['python3','-c',"assert int(open('a.txt').read())+int(open('b.txt').read())==42"],max_parallel=2,max_replans=1,max_seconds=120)
    def drive(self,graph):
        deadline=time.monotonic()+35
        while time.monotonic()<deadline:
            state=g.detail(self.store,graph['id'])
            for node in state['nodes']:
                if node['flow_id']:
                    flow=w.detail(self.store,node['flow_id'])
                    if flow['status'] in w.ACTIVE:self.flows.tick(flow['id'])
                    flow=w.detail(self.store,node['flow_id'])
                    if flow['status']=='awaiting_plan':self.flows.plan(flow['id'],dict(revision=flow['plan_revision'],text=flow['plan'],approve=True))
            self.graphs.tick(graph['id']);state=g.detail(self.store,graph['id'])
            if state['status'] not in ('running','validating','reviewing'):return state
            time.sleep(.03)
        self.fail('graph timed out '+repr(state))
    def test_integration_failure_reassignment_and_guarded_apply(self):
        graph=self.graphs.create(self.data());self.graphs.start(graph['id']);state=self.drive(graph)
        self.assertEqual(state['status'],'integration_failed',state.get('error'));self.assertTrue(all(n['status']=='done' for n in state['nodes']))
        self.assertEqual((self.project/'a.txt').read_text(),'0')
        self.graphs.reassign(graph['id'],'b','FIX_B: 전체 합이 42가 되도록 B를 수정하세요.')
        state=self.drive(graph);self.assertEqual(state['status'],'awaiting_apply',state.get('error'))
        evidence=self.graphs.diff(graph['id']);self.assertIn('a.txt',evidence['patch']);self.assertIn('b.txt',evidence['patch'])
        self.assertEqual(self.graphs.apply(graph['id'],evidence['digest'])['status'],'applied')
        self.assertEqual((self.project/'a.txt').read_text(),'20');self.assertEqual((self.project/'b.txt').read_text(),'22')
    def check_blocked_review(self, result, reason):
        data=self.data()
        data['nodes'][1]['goal']='NODE_B FIX_B'
        graph=self.graphs.create(data)
        self.graphs.start(graph['id'])
        with patch.object(g, 'answers', return_value=json.dumps(result)):
            state=self.drive(graph)
        self.assertEqual(state['status'], 'integration_failed')
        self.assertIn(reason, state['error'])
        self.assertEqual((self.project/'a.txt').read_text(), '0')

    def test_integration_requires_review_reason(self):
        self.check_blocked_review(dict(approved=True, summary='  '), '판단 근거')

    def test_integration_shows_rejection_reason(self):
        self.check_blocked_review(dict(approved=False, summary='missing boundary check'), 'missing boundary check')

    def test_integration_blocks_conflicting_approval(self):
        self.check_blocked_review(dict(approved=True, verdict='fail', summary='conflicting verdict'), 'conflicting verdict')

    def test_cycles_missing_dependencies_and_scope_validation(self):
        data=self.data();data['nodes'][0]['depends_on']=['b'];data['nodes'][1]['depends_on']=['a']
        with self.assertRaises(ValueError):g.definition(data)
        data=self.data();data['nodes'][0]['files']=['../outside']
        with self.assertRaises(ValueError):g.definition(data)
        self.assertTrue(g.overlap(['web/*'],['web/app.js']));self.assertFalse(g.overlap(['a.txt'],['b.txt']))
    def test_node_assignment_and_verified_artifact_guard(self):
        data=self.data();data['nodes']=data['nodes'][:1];data['validation']=data['nodes'][0]['validation']
        roles={role:dict(tool='codex',model='qa',effort='medium') for role in c.ROLES};roles['code']['tool']='claude';data['nodes'][0]['roles']=roles
        graph=self.graphs.create(data);self.graphs.start(graph['id']);state=self.drive(graph)
        self.assertEqual(state['status'],'awaiting_apply',state.get('error'))
        node=state['nodes'][0];self.assertEqual(c.detail(self.store,node['task_id'])['roles']['code']['tool'],'claude')
        workspace=self.graphs.node_run(node)['workspace'];(Path(workspace)/'a.txt').write_text('999')
        with self.assertRaises(c.Conflict):self.graphs.node_patch(node)

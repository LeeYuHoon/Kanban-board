import copy
import sys
import time
import unittest
import uuid
from kanban import task_graph as g, workflows as w, executions as r, collaboration as c
from tests import test_remote_execution as fixtures
from tests.test_task_graph import FAKE


class RemoteGraphTests(unittest.TestCase):
    setUp=fixtures.RemoteExecutionTests.setUp

    def test_remote_preparation_is_idempotent_and_requires_execution_grant(self):
        from kanban import policies
        from kanban.policy_import import digest
        self.gateway.authorize(self.device['id']);board=self.gateway.refresh_projects(self.device['id'])['projects'][0]
        roles={role:dict(tool='codex',model='qa',effort='medium') for role in c.ROLES}
        data=dict(task_id=uuid.uuid4().hex,base_commit=r.git(self.project,'rev-parse','HEAD'),patches=[],title='Remote isolated node',goal='Read only',roles=roles,policy=dict(body='Keep original unchanged',sha256=digest('Keep original unchanged'),hard_policy=policies.HARD_POLICY,version=1))
        first=self.gateway.prepare_graph(board['id'],data);again=self.gateway.prepare_graph(board['id'],data)
        self.assertEqual(first['id'],again['id']);self.assertEqual(first['board_id'],again['board_id'])
        self.assertEqual(len(r.listing(self.source,first['id'])),0)
        with self.assertRaises(ValueError):self.gateway.prepare_graph(board['id'],dict(data,goal='Different request'))
        self.gateway.revoke(self.device['id'])
        with self.assertRaises(ValueError):self.gateway.prepare_graph(board['id'],dict(data,task_id=uuid.uuid4().hex))

    def test_remote_and_main_nodes_integrate_without_remote_source_apply(self):
        for name in ('claude','codex'):(self.bin/name).write_text('#!'+sys.executable+'\n'+FAKE)
        for name in ('a.txt','b.txt'):(self.project/name).write_text('0')
        r.git(self.project,'add','.');r.git(self.project,'commit','-m','graph shared baseline')
        local=self.root/'main project';r.git(self.root,'clone',str(self.project),str(local))
        self.gateway.authorize(self.device['id']);remote_board=self.gateway.refresh_projects(self.device['id'])['projects'][0]
        board=self.main.create_board('Main graph',str(local));roles={role:dict(tool='codex',model='qa',effort='medium') for role in c.ROLES}
        task=c.create(self.main,dict(id=uuid.uuid4().hex,board_id=board['id'],title='Distributed graph',goal='The two values sum to 42.',roles=roles))
        runner=r.Manager(self.main,fixtures.Models());runner.configure({'parallelism':2});self.addCleanup(runner.stop)
        flows=w.Engine(self.main,runner);self.addCleanup(flows.stop)
        graphs=g.Engine(self.main,runner,flows,self.gateway);self.addCleanup(graphs.stop)
        nodes=[dict(id='a',title='Local A',goal='NODE_A',files=['a.txt'],depends_on=[],validation=['python3','-c',"assert int(open('a.txt').read())==20"]),dict(id='b',title='Remote B',goal='NODE_B FIX_B',files=['b.txt'],depends_on=['a'],validation=['python3','-c',"assert int(open('a.txt').read())+int(open('b.txt').read())==42"],remote_board_id=remote_board['id'])]
        state=graphs.create(dict(task_id=task['id'],nodes=nodes,validation=['python3','-c',"assert int(open('a.txt').read())+int(open('b.txt').read())==42"],max_parallel=2,max_replans=1,max_seconds=180));graphs.start(state['id'])
        deadline=time.monotonic()+50
        while time.monotonic()<deadline:
            state=g.detail(self.main,state['id'])
            for node in state['nodes']:
                if not node.get('flow_id') or node['status']!='running':continue
                if node.get('remote_board_id'):
                    flow=self.gateway.poll_flow(node['flow_id'])
                    if flow['status']=='awaiting_plan':self.gateway.flow_action(flow['id'],'plan',data=dict(revision=flow['plan_revision'],text=flow['plan'],approve=True))
                else:
                    flow=w.detail(self.main,node['flow_id'])
                    if flow['status']=='awaiting_plan':flows.plan(flow['id'],dict(revision=flow['plan_revision'],text=flow['plan'],approve=True))
                    elif flow['status'] in w.ACTIVE:flows.tick(flow['id'])
            graphs.tick(state['id']);state=g.detail(self.main,state['id'])
            if state['status'] not in ('running','validating','reviewing'):break
            time.sleep(.05)
        self.assertEqual(state['status'],'awaiting_apply',state.get('error'))
        self.assertEqual((local/'a.txt').read_text(),'0');self.assertEqual((self.project/'b.txt').read_text(),'0')
        self.assertTrue(state['nodes'][1]['remote_patch_sha256'])
        evidence=graphs.diff(state['id']);graphs.apply(state['id'],evidence['digest'])
        self.assertEqual((local/'a.txt').read_text(),'20');self.assertEqual((local/'b.txt').read_text(),'22')
        self.assertEqual((self.project/'a.txt').read_text(),'0');self.assertEqual((self.project/'b.txt').read_text(),'0')

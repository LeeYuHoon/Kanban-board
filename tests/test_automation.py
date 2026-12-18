"""Run controls on disposable Git repositories. Only the browser test uses a real browser."""
import json
import os
import sys
import time
import unittest
import uuid

from kanban import task_report, automation as a, browser_check, collaboration as c, executions as runs
from kanban import task_graph as graph, workflows as flows, parallel_reviews
from tests import test_workflows, test_task_graph


class ControlsTests(unittest.TestCase):

    def setUp(self):
        # WorkflowTests uses super(), so give its fixture a real WorkflowTests instance.
        fixture = test_workflows.WorkflowTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        self.store, self.engine, self.project = fixture.store, fixture.engine, fixture.project
        self.bin = fixture.bin
        self.item = fixture.task(tool='codex')
        with self.store.connect() as db:
            roles = {role:dict(tool='codex',model='qa',effort='medium') for role in c.ROLES}
            db.execute('UPDATE collaboration_tasks SET roles=? WHERE id=?',(json.dumps(roles),self.item['id']))

    def create(self, **options):
        return self.engine.create(self.item['id'],dict(id=uuid.uuid4().hex,revision=1,
            validation=['python3','-m','unittest','test_app'],max_retries=1,automation=options))

    def advance(self,state):
        deadline = time.monotonic()+30
        while state['status'] in flows.ACTIVE and time.monotonic()<deadline:
            self.engine.tick(state['id'])
            state = flows.detail(self.store,state['id'])
            time.sleep(.04)
        return state

    def test_auto_keeps_final_gate_and_reverses_only_its_patch(self):
        state = self.advance(self.create(mode='night',criteria=['returns 42']))
        self.assertEqual(state['status'],'awaiting_approval', state['error'])
        self.assertEqual(state['plan_versions'][0]['source'],'automatic')
        self.assertEqual((self.project/'app.py').read_text(),'ANSWER=0\n')
        self.assertEqual(sum(m['count'] for m in flows.listing(self.store,self.item['id'])[0]['usage']),5)
        digest = dict(digest=state['verified_digest'])
        identifier = state['id']
        with self.assertRaises(c.Conflict):
            self.engine.apply(identifier,digest)
        with self.assertRaises(c.Conflict):
            self.engine.control(identifier,'criteria',dict(digest='old',items=['verified']))
        self.engine.control(identifier,'criteria',dict(digest,items=['implemented']))
        with self.assertRaises(c.Conflict):
            self.engine.apply(identifier,digest)
        self.engine.control(identifier,'criteria',dict(digest,items=['verified']))
        applied = self.engine.apply(identifier,digest)
        self.assertEqual(applied['status'],'applied')
        report=task_report.build(self.store,self.item['id'])['markdown']
        self.assertIn('자동 승인한 계획',report)
        self.assertIn('야간 작업 보고서',report)
        self.assertIn('[검증 완료] returns 42',report)
        payload = dict(sha256=applied['applied_sha256'])
        file = self.project/'app.py'
        file.write_text('user edit')
        with self.assertRaises(c.Conflict):
            self.engine.control(identifier,'undo',payload)
        self.assertEqual(file.read_text(),'user edit')
        file.write_text('ANSWER=42\n')
        os.utime(file,(1000000000,1000000000))
        self.engine.control(identifier,'undo',payload)
        self.assertEqual(file.read_text(),'ANSWER=0\n')
        self.assertFalse(runs.git(self.project,'status','--porcelain'))
        with self.assertRaises(c.Conflict):
            self.engine.control(identifier,'undo',payload)

    def test_automatic_handoff_uses_selected_assignment_only(self):
        with self.store.connect() as db:
            roles = {role:dict(tool='claude' if role=='review' else 'codex',model='qa',effort='medium') for role in c.ROLES}
            db.execute('UPDATE collaboration_tasks SET roles=? WHERE id=?',(json.dumps(roles),self.item['id']))
        (self.bin/'codex').write_text('#!'+sys.executable+'\nimport json;print(json.dumps({"type":"turn.failed","error":{"code":"insufficient_quota"}}))\n')
        state=self.advance(self.create(mode='assisted',fallback='review'))
        self.assertEqual(state['status'],'awaiting_plan',state['error'])
        self.assertEqual(state['roles']['plan']['tool'],'claude')
        self.assertEqual(state['roles']['code']['tool'],'codex')
        self.assertEqual(len(state['attempts']),2)
        run=state['attempts'][-1]['run_id']
        runs.record_usage(self.store,run,dict(input_tokens=123,output_tokens=45))
        runs.record_usage(self.store,run,dict(input_tokens=-1,output_tokens=True))
        rows=flows.listing(self.store,self.item['id'])[0]['usage']
        self.assertEqual([(r['inputs'],r['outputs']) for r in rows if r['measured']],[(123,45)])

    def test_interrupted_read_only_plan_restarts_once(self):
        state=self.advance(self.create())
        self.assertEqual(state['status'],'awaiting_plan')
        identifier=state['id']
        state.update(status='running',current_run=state['parent'],parent=None)
        state['automation']['mode']='auto'
        with self.store.connect() as db:
            db.execute("UPDATE workspace_runs SET status='interrupted' WHERE id=?",(state['current_run'],))
        self.engine._save(state)
        restored=flows.Engine(self.store,self.engine.runner)
        self.addCleanup(restored.stop)
        restored.tick(identifier)
        saved=flows.detail(self.store,identifier)
        self.assertEqual(saved['status'],'running')
        self.assertTrue(saved['automation']['recovered'])
        self.assertIsNone(saved['current_run'])
        saved['current_run']=state['current_run']
        restored._save(saved)
        again=flows.Engine(self.store,self.engine.runner)
        self.addCleanup(again.stop)
        self.assertEqual(flows.detail(self.store,identifier)['status'],'paused')

    def test_due_booking_runs_once(self):
        state=self.create(mode='auto',start_at=int(time.time())+30)
        self.engine.tick(state['id'])
        self.assertEqual(flows.detail(self.store,state['id'])['attempts'],[])
        state['automation']['start_at']=1
        self.engine._save(state)
        result=self.advance(state)
        self.assertEqual(result['status'],'awaiting_approval',result['error'])
        self.assertEqual(sum(a['stage']=='plan' for a in result['attempts']),1)

    def test_manual_stops_after_code(self):
        state=self.advance(self.create(mode='manual'))
        self.assertEqual(state['status'],'awaiting_plan')
        state=self.engine.plan(state['id'],dict(revision=state['plan_revision'],text=state['plan'],approve=True))
        state=self.advance(state)
        self.assertEqual((state['stage'],state['status']),('validate','paused'))
        self.assertIsNone(state['current_run'])

    def test_booking_persists_and_blocks_stale_revision(self):
        state=self.create(mode='auto',start_at=int(time.time())+300)
        self.engine.stop()
        restored=flows.Engine(self.store,self.engine.runner)
        self.addCleanup(restored.stop)
        restored.tick(state['id'])
        saved=flows.detail(self.store,state['id'])
        self.assertTrue(saved['scheduled'])
        self.assertEqual(saved['attempts'],[])
        self.assertIn(saved['status'],flows.ACTIVE)
        saved['automation']['start_at']=1
        restored._save(saved)
        with self.store.connect() as db:
            db.execute('UPDATE collaboration_tasks SET revision=2 WHERE id=?',(self.item['id'],))
        restored.tick(state['id'])
        self.assertEqual(flows.detail(self.store,state['id'])['status'],'failed')

    def test_memory_is_opt_in_and_deletable(self):
        a.memory(self.store,self.item['id'],{'text':'Use UTF-8'})
        self.assertNotIn('Use UTF-8',self.engine._context(self.create()))
        option=a.configure(self.store,self.item,dict(memory=True))
        self.assertIn('Use UTF-8',a.context(dict(automation=option)))
        self.assertEqual(a.memory(self.store,self.item['id'],{'text':''}),{'text':''})

    def test_fallback_and_recovery_are_bounded(self):
        state=self.create(mode='auto')
        failure=dict(status='failed',failure_kind='quota')
        self.assertFalse(a.recover(state,failure))
        state['automation']['fallback']=dict(tool='claude',model='qa',effort='medium')
        self.assertTrue(a.recover(state,failure))
        self.assertFalse(a.recover(state,failure))
        self.assertTrue(a.recover(state,dict(status='interrupted')))
        self.assertFalse(a.recover(state,dict(status='interrupted')))
        state['stage']='code'
        self.assertFalse(a.recover(state,dict(status='interrupted')))

    @unittest.skipUnless(browser_check.chrome(),'requires Chrome')
    def test_before_and_after_screens(self):
        page=self.project/'index.html'
        page.write_text('<html><title>Before</title><body>Before</body></html>')
        runs.git(self.project,'add','index.html')
        runs.git(self.project,'commit','-m','before')
        base=runs.git(self.project,'rev-parse','HEAD')
        page.write_text('<html><title>After</title><body>After</body></html>')
        out=self.store.path.parent/'captures'
        settings=browser_check.config(dict(compare=True,clicks=False,command=None,paths=['/index.html']))
        report=browser_check.check(self.project,base,settings,out)
        self.assertEqual(len(report['pages']),2)
        for p in report['pages']:
            self.assertIn('before',p,p.get('before_note'))
            self.assertNotEqual((out/p['before']).read_bytes(),(out/p['screenshot']).read_bytes())


class AutomaticGraphTests(unittest.TestCase):
    def test_parallel_criteria_keep_the_less_certain_assessment(self):
        def result(value):
            return dict(result=parallel_reviews.parse(json.dumps(dict(approved=True,summary='ok',
                checks=[dict(status=value,evidence=value+' evidence')]))))
        merged=parallel_reviews.merge([result('verified'),result('implemented')])
        self.assertEqual(merged['checks'][0]['status'],'implemented')
        self.assertIn('verified evidence',merged['checks'][0]['evidence'])
        self.assertNotIn('checks',parallel_reviews.merge([result('pending'),result('bogus')]))

    def test_file_owner_must_be_unique(self):
        nodes=[dict(id='a',files=['src/']),dict(id='b',files=['app.py'])]
        self.assertEqual(graph.repair_owner(nodes,'src/file.py:15'), 'a')
        self.assertIsNone(graph.repair_owner(nodes,'src/file.py and app.py'))
        self.assertIsNone(graph.repair_owner(nodes,'unknown'))

    def test_only_responsible_node_retries(self):
        fixture=test_task_graph.GraphTests()
        fixture.setUp()
        self.addCleanup(fixture.doCleanups)
        data=fixture.data()
        data['validation'][-1]+=", 'FIX_B b.txt'"
        plan=fixture.graphs.create(data)
        fixture.graphs.start(plan['id'],autonomous=True)
        result=fixture.drive(plan)
        self.assertEqual(result['status'],'awaiting_apply',result.get('error'))
        self.assertEqual([r['node'] for r in result['repairs']],['b'])
        self.assertEqual((fixture.project/'b.txt').read_text(),'0')
        digest=fixture.graphs.diff(plan['id'])['digest']
        fixture.graphs.apply(plan['id'],digest)
        changed=fixture.project/'a.txt'
        changed.write_text('my edit')
        with self.assertRaises(c.Conflict):
            fixture.graphs.undo(plan['id'],digest)
        changed.write_text('20')
        self.assertTrue(fixture.graphs.undo(plan['id'],digest)['undone_at'])
        self.assertEqual((fixture.project/'b.txt').read_text(),'0')

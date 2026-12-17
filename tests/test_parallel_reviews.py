import copy
import json
from pathlib import Path
import sys
import time
import unittest
import uuid
from kanban import collaboration as c, executions as r, workflows as w
from kanban.parallel_reviews import parse, merge
from tests import test_executions as fixture
from tests.test_workflows import FLOW_FAKE


class ParallelReviewTests(unittest.TestCase):
    def setUp(self):
        fixture.ExecutionTests.setUp(self)
        source=FLOW_FAKE.replace("if '검수 결과를 JSON' in prompt:","if 'JSON 하나로 답하세요' in prompt:")
        source=source.replace("text='계획 또는 실행 완료'", "import time\nif '독립 담당' in prompt:time.sleep(.4)\ntext='계획 또는 실행 완료'")
        for tool in ('claude','codex'):(self.bin/tool).write_text('#!'+sys.executable+'\n'+source)
        (self.project/'app.py').write_text('ANSWER=0\n')
        (self.project/'test_app.py').write_text('import unittest\nfrom app import ANSWER\nclass Check(unittest.TestCase):\n def test_answer(self):self.assertEqual(ANSWER,42)\n')
        r.git(self.project,'add','.');r.git(self.project,'commit','-m','tests')
        self.manager.configure(dict(parallelism=2))
        self.engine=w.Engine(self.store,self.manager);self.addCleanup(self.engine.stop)

    def create(self):
        roles={role:dict(tool='codex',model='qa',effort='medium') for role in c.ROLES}
        for role in ('test','review'):roles[role]['additional']=[dict(tool='claude',model='qa',effort='medium')]
        task=c.create(self.store,dict(id=uuid.uuid4().hex,board_id=self.board['id'],title='Parallel',goal='Implement ANSWER=42',roles=roles))
        flow=self.engine.create(task['id'],dict(id=uuid.uuid4().hex,revision=1,validation=['python3','-m','unittest','test_app'],max_retries=0,max_runs=20))
        return task,flow

    def advance(self,flow,until=None):
        deadline=time.monotonic()+25;peak=0
        while time.monotonic()<deadline:
            self.engine.tick(flow['id']);flow=w.detail(self.store,flow['id'])
            with self.store.connect() as db:peak=max(peak,db.execute("SELECT count(*) FROM workspace_runs WHERE flow_id=? AND status IN ('preparing','running')",(flow['id'],)).fetchone()[0])
            if until and until(flow):return flow,peak
            if flow['status']=='awaiting_plan':flow=self.engine.plan(flow['id'],dict(revision=flow['plan_revision'],text=flow['plan'],approve=True))
            if flow['status'] not in w.ACTIVE:return flow,peak
            time.sleep(.03)
        self.fail('timeout '+repr(flow))

    def test_both_stages_overlap_and_keep_same_frozen_workspace(self):
        task,flow=self.create();state,peak=self.advance(flow)
        self.assertEqual(state['status'],'awaiting_approval',state)
        self.assertEqual(peak,2)
        groups=[*state['review_history'],state['parallel_group']]
        self.assertEqual([g['stage'] for g in groups],['test','review'])
        for group in groups:
            children=[r.detail(self.store,m['run_id']) for m in group['members']]
            self.assertEqual(len({child['workspace'] for child in children}),1)
            self.assertEqual(len({child['parent_run'] for child in children}),1)
            self.assertTrue(all(not child['write_allowed'] for child in children))
            self.assertTrue(group['result']['approved'])
        self.assertEqual((self.project/'app.py').read_text(),'ANSWER=0\n')

    def test_revision_request_reruns_both_groups_on_the_changed_code(self):
        task,flow=self.create();state,_=self.advance(flow)
        self.assertEqual(state['status'],'awaiting_approval',state)
        first=self.engine.diff(flow['id'])['digest'];earlier=[*state['review_history'],state['parallel_group']]
        revised=self.engine.revise(flow['id'],{'feedback':'주석을 한 줄 추가'})
        self.assertIsNone(revised['parallel_group']);self.assertEqual(len(revised['review_history']),2,'finished groups are kept as history')
        again,peak=self.advance(revised)
        self.assertEqual(again['status'],'awaiting_approval',again);self.assertEqual(peak,2)
        groups=[*again['review_history'],again['parallel_group']]
        self.assertEqual([g['stage'] for g in groups],['test','review','test','review'])
        second=self.engine.diff(flow['id'])
        self.assertNotEqual(second['digest'],first);self.assertIn('# revised',second['patch'])
        for group in groups[2:]:
            self.assertEqual(group['digest'],again['verified_digest'],'new groups judged the revised code')
            self.assertTrue(group['result']['approved']);self.assertEqual(len(group['members']),2)
            self.assertFalse({m['run_id'] for m in group['members']}&{m['run_id'] for g in earlier for m in g['members']})
        with self.assertRaises(c.Conflict):self.engine.apply(flow['id'],{'digest':first})
        self.assertEqual(self.engine.apply(flow['id'],{'digest':second['digest']})['status'],'applied')
        self.assertEqual((self.project/'app.py').read_text(),'ANSWER=42\n# revised\n')

    def test_one_slot_waits_without_losing_members(self):
        self.manager.configure(dict(parallelism=1));_,flow=self.create();state,peak=self.advance(flow)
        self.assertEqual(state['status'],'awaiting_approval',state)
        self.assertEqual(peak,1)
        self.assertEqual(len(state['parallel_group']['members']),2)

    def test_disagreement_gets_one_cross_review_then_pauses(self):
        path=self.bin/'claude';source=path.read_text()
        source=source.replace("if '--print' in sys.argv:","if '검수 결과를 JSON' in prompt:text=json.dumps({'approved':False,'summary':'Evidence needs confirmation','findings':[]})\nif '--print' in sys.argv:")
        path.write_text(source)
        _,flow=self.create();state,_=self.advance(flow)
        self.assertEqual(state['status'],'paused',state)
        self.assertEqual(state['parallel_group']['round'],1)
        self.assertTrue(state['parallel_group']['result']['disagreement'])
        self.assertTrue(state['restart_code'])
        self.assertEqual(len([a for a in state['attempts'] if a['stage']=='review']),4)
        state=self.engine.accept(state['id'],dict(pending=state['rejected_pending']['id']))
        self.assertEqual((state['status'],state['parallel_group'],state['notes'][0]['accepted']),('awaiting_approval',None,True),'the user settles a lasting disagreement')

    def test_changed_code_invalidates_the_whole_group(self):
        _,flow=self.create();state,_=self.advance(flow,lambda f:f.get('parallel_group') and len(self.manager.children)==2)
        parent=r.detail(self.store,state['parallel_group']['parent'])
        (Path(parent['workspace'])/'app.py').write_text('ANSWER=99\n')
        self.engine.tick(state['id']);state=w.detail(self.store,state['id'])
        self.assertEqual(state['status'],'paused');self.assertTrue(state['restart_code'])

    def test_failed_member_cannot_count_as_group_success(self):
        path=self.bin/'claude';source=path.read_text().replace("text='계획 또는 실행 완료'","if '독립 담당' in prompt:raise SystemExit(1)\ntext='계획 또는 실행 완료'");path.write_text(source)
        _,flow=self.create();state,_=self.advance(flow)
        self.assertEqual(state['status'],'paused',state)
        self.assertNotIn('review',state)

    def test_budget_stops_before_next_group(self):
        _,flow=self.create();flow['max_runs']=5;self.engine._save(flow)
        state,_=self.advance(flow)
        self.assertEqual(state['status'],'paused',state);self.assertTrue(state['budget_exhausted'])
        self.assertEqual(len(state['attempts']),5)

    def test_cancel_stops_every_member_and_restart_does_not_duplicate(self):
        _,flow=self.create();state,_=self.advance(flow,lambda f:f.get('parallel_group') and len(self.manager.children)==2)
        self.assertEqual(len(self.manager.children),2)
        paused=self.engine.pause(state['id']);self.assertEqual(paused['status'],'paused')
        deadline=time.monotonic()+8
        while self.manager.children and time.monotonic()<deadline:time.sleep(.03)
        self.assertFalse(self.manager.children)
        ids=[m['run_id'] for m in paused['parallel_group']['members']]
        self.assertTrue(all(r.detail(self.store,i)['status'] not in r.ACTIVE for i in ids))
        recovered=w.Engine(self.store,self.manager);self.addCleanup(recovered.stop)
        recovered.tick(state['id'])
        self.assertEqual(w.detail(self.store,state['id'])['status'],'paused')

    def test_role_schema_preserves_legacy_and_bounds_members(self):
        legacy=c.roles(copy.deepcopy(c.DEFAULT_ROLES));self.assertNotIn('additional',legacy['test'])
        value=copy.deepcopy(legacy);value['review']['additional']=[legacy['code']]
        self.assertEqual(len(c.members(c.roles(value)['review'])),2)
        value['review']['additional']=[legacy['code']]*4
        with self.assertRaises(ValueError):c.roles(value)
        value=copy.deepcopy(legacy);value['plan']['additional']=[legacy['code']]
        with self.assertRaises(ValueError):c.roles(value)

    def test_unverified_member_is_no_disagreement_and_waits_for_the_user(self):
        path=self.bin/'claude';source=path.read_text()
        source=source.replace("if '--print' in sys.argv:","if 'JSON 하나로 답하세요' in prompt and '독립 담당' in prompt:text=json.dumps({'verdict':'unverified','summary':'No defect','findings':[],'unverified':[{'item':'Browser','reason':'No browser'}]})\nif '--print' in sys.argv:",1)
        path.write_text(source)
        _,flow=self.create()
        for stage in ('test','review'):
            flow,_=self.advance(flow)
            self.assertEqual((flow['status'],flow['stage']),('paused',stage),flow)
            pending=flow['unverified_pending'];self.assertEqual(pending['result']['unverified'][0]['reviewers'],[2]);self.assertFalse(pending['result']['disagreement'])
            flow=self.engine.confirm(flow['id'],dict(pending=pending['id'],items=[dict(result='ok',note='')]))
        self.assertEqual(flow['status'],'awaiting_approval',flow)
        self.assertEqual([a['stage'] for a in flow['attempts']].count('code'),1)
        self.assertEqual([g['stage'] for g in [*flow['review_history'],flow['parallel_group']]],['test','review'])

    def test_verdict_rules(self):
        answer=lambda **v:parse(json.dumps(dict(dict(summary='s'),**v),ensure_ascii=False))
        high=dict(title='t',file='f',severity='high',evidence='e',reproduction='r')
        self.assertEqual(answer(approved=True)['verdict'],'pass');self.assertEqual(answer(approved=False)['verdict'],'fail')
        self.assertEqual(answer(verdict='pass')['verdict'],'pass');self.assertTrue(answer(verdict='pass')['approved'])
        self.assertEqual(answer(verdict='pass',unverified=['x'])['verdict'],'unverified','a pass with open items is not a pass')
        self.assertEqual(answer(verdict='unverified',unverified=['x'],findings=[high])['verdict'],'fail','a real defect wins')
        self.assertEqual(answer(verdict='pass',approved=False)['verdict'],'fail')
        self.assertEqual(answer(approved=False,unverified=['x'])['verdict'],'fail')
        low=dict(high,severity='low');medium=dict(high,severity='medium')
        kept=answer(verdict='fail',findings=[low,low]);self.assertEqual((kept['verdict'],kept['approved'],len(kept['findings'])),('pass',True,2),'minor findings alone are no reason to code again')
        self.assertEqual(answer(verdict='fail',findings=[low],unverified=['x'])['verdict'],'unverified')
        self.assertEqual(answer(verdict='fail',findings=[low,medium])['verdict'],'fail')
        self.assertEqual(answer(verdict='fail',findings=[])['verdict'],'fail','a rejection without a list is still a rejection')
        self.assertEqual(len(answer(verdict='unverified')['unverified']),1,'there is always something to confirm')
        for bad in (dict(),dict(verdict='maybe'),dict(verdict='unverified',unverified='x'),dict(verdict='unverified',unverified=[dict(reason='no item')])):
            with self.assertRaises(ValueError,msg=str(bad)):answer(**bad)

    def test_merge_retains_minority_evidence_and_rejects_invalid_result(self):
        finding=dict(title='Duplicate request',file='api.py:4',severity='high',evidence='counter increments twice',reproduction='submit twice')
        result=merge([dict(result=dict(approved=True,summary='ok',findings=[])),dict(result=dict(approved=False,summary='bug',findings=[finding]))])
        self.assertFalse(result['approved']);self.assertTrue(result['disagreement'])
        self.assertEqual(result['findings'][0]['reviewers'],[2])
        with self.assertRaises(ValueError):parse('{"approved":"true","summary":"ok"}')
        self.assertFalse(parse(json.dumps(dict(approved=True,summary='incorrect approval',findings=[finding])))['approved'])

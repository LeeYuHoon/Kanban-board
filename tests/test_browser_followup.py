"""Automatic follow-up never supplies a user confirmation or applies the change."""
from pathlib import Path
import tempfile
import unittest

from kanban import browser_followup as follow, browser_check as chrome
from tests import test_automation


class FollowupTests(unittest.TestCase):
    def setUp(self):
        case=test_automation.ControlsTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.engine=case.engine
        self.state=case.create(mode='night')
        self.state.update(stage='review', verified_digest='first',
            browser_check=dict(paths=[],command=None),
            browser=dict(passed=True,digest='first',pages=[
                dict(viewport='desktop',path='/index.html',clicks=[dict(kind='fold')])]))
        self.result=dict(unverified=[dict(item='FAQ 항목을 다시 닫을 수 있는지',reason='기록 없음',how='다시 클릭')])

    def test_unsupported_or_unbudgeted_checks_still_wait(self):
        for item in ('인증 메일 수신','실제 결제','권한 거부'):
            self.engine.await_check(self.state,dict(unverified=[dict(item=item)]))
            self.assertEqual(self.state['status'],'paused')
            self.assertNotIn('followup',self.state)
        for value in (dict(max_runs=1),dict(verified_digest='changed'),
                      dict(browser_check=dict(clicks=False)),dict(automation=dict(mode='assisted'))):
            state=dict(self.state,**value)
            self.assertFalse(follow.schedule(self.engine,state,self.result))

    def test_parallel_recheck_same_stage_once_without_assuming_success(self):
        state=self.state
        state['parallel_group']={'result':self.result}
        self.engine.await_check(state,self.result)
        self.assertEqual(state['stage'],'browser')
        self.assertNotIn('parallel_group',state)
        self.assertEqual(len(state['review_history']),1)
        self.assertEqual(follow.settings(state)['paths'],['/index.html'])
        with self.assertRaises(ValueError):
            chrome.config(follow.settings(state))
        follow.finish(self.engine,state,dict(id='probe',status='succeeded'),dict(observations=[{'questions':['테스트']}]))
        self.assertEqual((state['stage'],state['status']),('review','running'))
        self.assertIn('테스트',follow.context(state))
        self.assertNotIn('confirmations',state)
        self.engine.await_check(state,self.result)
        self.assertEqual(state['status'],'paused')
        self.assertEqual(state['unverified_pending']['result'],self.result)
        self.assertEqual(follow.context(dict(state,verified_digest='new')),'')

    def test_no_evidence_restores_original_question(self):
        self.state['stage']='test'
        self.engine.await_check(self.state,self.result)
        follow.finish(self.engine,self.state,dict(id='probe',status='failed'),None)
        self.assertEqual(self.state['status'],'paused')
        self.assertEqual(self.state['unverified_pending']['stage'],'test')
        self.assertEqual(self.state['unverified_pending']['result'],self.result)

    @unittest.skipUnless(chrome.chrome(),'requires Chrome')
    def test_independent_closing_and_broken_control_in_chrome(self):
        with tempfile.TemporaryDirectory() as path:
            root=Path(path)
            html=''.join('<details><summary>Question %s</summary><p>Answer</p></details>'%i for i in range(3))
            (root/'index.html').write_text(html)
            stuck='<script>document.querySelector("summary").onclick=e=>{if(e.target.parentElement.open)e.preventDefault()}</script>'
            (root/'broken.html').write_text(html+stuck)
            settings=dict(paths=['/index.html','/broken.html'],command=None,followup='folds')
            report=chrome.check(root,'',settings,root/'report')
            normal,broken=report['observations']
            self.assertEqual(normal['initial']['visible'],[False]*3)
            self.assertEqual(normal['clicks'][2]['visible'],[True]*3)
            self.assertEqual(normal['clicks'][3]['visible'],[True,False,True])
            self.assertEqual(normal['clicks'][-1]['visible'],[False]*3)
            self.assertEqual(broken['clicks'][-1]['visible'],[True,False,False])

    def test_report_keeps_actions_and_marks_outdated_observations(self):
        from kanban import task_report
        self.state.pop('browser')
        self.state['followup']=dict(digest='old',observations=[
            dict(path='/demo',title='팝업',steps=[dict(action='Esc',result='닫힘 | 포커스 복귀')])])
        self.engine._save(self.state)
        markdown=task_report.build(self.engine.store,self.state['task_id'])['markdown']
        self.assertIn('Chrome 추가 검증 (이후 코드가 바뀜)',markdown)
        self.assertIn(r'| Esc | 닫힘 \| 포커스 복귀 |',markdown)

    def test_unrelated_buttons_are_not_popup_targets(self):
        page=self.state['browser']['pages'][0]
        page['clicks']=[dict(kind='button',label='Save')]
        result=dict(unverified=[dict(item='팝업 닫기')])
        self.assertFalse(follow.schedule(self.engine,self.state,result))
        self.state['browser']['pages'].append(dict(page,path='/help',clicks=[dict(kind='button',popup=True)]))
        self.assertTrue(follow.schedule(self.engine,self.state,result))
        self.assertEqual(follow.settings(self.state)['paths'],['/help'])

    def test_plan_uses_only_observed_targets_and_fixed_actions(self):
        page=self.state['browser']['pages'][0]
        page.update(clicks=[dict(kind='button',popup=True),dict(kind='tab')],typing=dict(forms=[{}]),links=dict(items=[{}]))
        result=dict(unverified=[dict(item=s) for s in ('양식 재제출','탭 전환','팝업 닫기','뒤로 가기')])
        self.assertFalse(follow.schedule(self.engine,self.state,dict(unverified=result['unverified']+[dict(item='결제 양식')])))
        self.assertTrue(follow.schedule(self.engine,self.state,result))
        settings=follow.settings(self.state)
        self.assertEqual(chrome.config(settings,internal=True)['followup'],{'/index.html':['forms','tabs','popup','back']})
        with self.assertRaises(ValueError):
            chrome.config(settings)
        for plan in ({'/unknown':['tabs']},{'/index.html':['eval']},{'/index.html':['tabs','tabs']}):
            with self.assertRaises(ValueError):
                chrome.config(dict(settings,followup=plan),internal=True)

    @unittest.skipUnless(chrome.chrome(),'requires Chrome')
    def test_sequences_in_chrome(self):
        with tempfile.TemporaryDirectory() as path:
            root=Path(path)
            (root/'index.html').write_text(SCENE)
            (root/'next.html').write_text('<h1>Next</h1>')
            (root/'broken.html').write_text(SCENE.replace('switchTab(this)','void 0').replace('<dialog','<dialog oncancel="event.preventDefault()"'))
            plan={'/index.html':['forms','tabs','popup','back'],'/broken.html':['tabs','popup']}
            report=chrome.check(root,'',dict(paths=list(plan),command=None,followup=plan),root/'report')
            form,tabs,popup,back,stuck,blocked=[o['steps'] for o in report['observations']]
            self.assertIn('이벤트 0',form[0]['result'])
            self.assertIn('이벤트 1',form[2]['result'])
            self.assertIn('표시 Blue',tabs[1]['result'])
            self.assertIn('표시 Red',tabs[2]['result'])
            self.assertIn('닫힘 · 포커스 열기 버튼',popup[1]['result'])
            self.assertIn('닫힘',popup[3]['result'])
            self.assertIn('Next',back[1]['result'])
            self.assertEqual(back[0]['result'],back[2]['result'])
            self.assertIn('표시 Red',stuck[1]['result'])
            self.assertIn('표시',blocked[1]['result'])


SCENE = """<!doctype html><meta charset="utf-8"><h1>Home</h1>
<form onsubmit="event.preventDefault();document.querySelector('output').textContent='Done'">
<input required aria-label="Name"><button>Submit</button><output role="status"></output></form>
<div role="tablist"><button role="tab" aria-selected="true" onclick="switchTab(this)">First</button>
<button role="tab" aria-selected="false" onclick="switchTab(this)">Second</button></div>
<div role="tabpanel">Red</div><div role="tabpanel" hidden>Blue</div>
<script>function switchTab(t){document.querySelectorAll('[role=tab]').forEach((b,i)=>{
b.setAttribute('aria-selected',b===t);document.querySelectorAll('[role=tabpanel]')[i].hidden=b!==t})}</script>
<button aria-haspopup="dialog" onclick="document.querySelector('dialog').showModal()">Open</button>
<dialog><button onclick="this.closest('dialog').close()">Close</button></dialog>
<a href="next.html">Continue</a>"""

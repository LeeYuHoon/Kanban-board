import json
import os
from pathlib import Path
import subprocess
import sys
import time
import unittest
import uuid
from unittest.mock import patch

import tests.test_executions as fixture
from kanban import workflows as w, executions as r, collaboration as c
from kanban.workspace_artifacts import capture,patch_bytes,answers
from kanban.validation_worker import profile
from kanban.ollama_worker import Files

FLOW_FAKE=r'''
import json,pathlib,sys
prompt=sys.stdin.read()
if '구현 담당' in prompt:pathlib.Path('app.py').write_text('ANSWER=42\n')
if '구현 담당' in prompt and '사용자 수정 요청' in prompt:pathlib.Path('app.py').write_text('ANSWER=42\n# revised\n')
text='계획 또는 실행 완료'
if '자동 협업 단계: preparation' in prompt:
 text=json.dumps(dict(objective='Return 42',evidence=['app.py defines ANSWER'],questions=[],excluded=['No database changes'],roles=[dict(id='qa',name='Implementation and QA',reason='Small change',goal='Return 42 and verify',scope='app.py and existing tests',deliverable='Fix and test results',acceptance='test_app passes',stage='test',stages=['code','test'],depends_on=[])]))
if '검수 결과를 JSON' in prompt:text=json.dumps({'approved':True,'summary':'검증 확인'})
if '--print' in sys.argv:
 print(json.dumps({'type':'assistant','message':{'content':[{'type':'text','text':text}]}}),flush=True)
 print(json.dumps({'type':'result','subtype':'success','is_error':False,'result':text}),flush=True)
else:
 print(json.dumps({'type':'item.completed','item':{'type':'agent_message','text':text}}),flush=True)
 print(json.dumps({'type':'turn.completed'}),flush=True)
'''

class WorkflowTests(fixture.ExecutionTests):
    # Reuse execution fixture setup, not inherited execution tests in this suite.
    def setUp(self):
        super().setUp()
        for name in ('claude','codex'):(self.bin/name).write_text('#!'+sys.executable+'\n'+FLOW_FAKE)
        (self.project/'app.py').write_text('ANSWER=0\n')
        (self.project/'test_app.py').write_text('import unittest\nfrom app import ANSWER\nclass Check(unittest.TestCase):\n def test_answer(self): self.assertEqual(ANSWER,42)\n')
        r.git(self.project,'add','.');r.git(self.project,'commit','-m','validation fixture')
        self.engine=w.Engine(self.store,self.manager);self.addCleanup(self.engine.stop)

    def flow(self,tool='codex'):
        task=self.task(tool=tool)
        with self.store.connect() as db:
            roles={k:dict(tool=tool,model='qa',effort='medium') for k in c.ROLES}
            db.execute('UPDATE collaboration_tasks SET roles=? WHERE id=?',(json.dumps(roles),task['id']))
        data=dict(id=uuid.uuid4().hex,revision=1,validation=['python3','-m','unittest','test_app'],max_retries=0)
        return task,self.engine.create(task['id'],data),data

    def complete_flow(self,flow):
        deadline=time.monotonic()+20
        while time.monotonic()<deadline:
            self.engine.tick(flow['id']);flow=w.detail(self.store,flow['id'])
            if flow['status']=='awaiting_plan':
                flow=self.engine.plan(flow['id'],dict(revision=flow['plan_revision'],text=flow['plan'],approve=True))
            if flow['status'] not in w.ACTIVE:return flow
            time.sleep(.04)
        self.fail('flow timeout '+repr(flow))

    def test_a_command_that_runs_no_test_is_not_reported_as_passed(self):
        from kanban import task_report
        task,old,data=self.flow();self.engine.pause(old['id'],cancel=True)
        prompts=[];real=self.manager.start
        def start(*args,**kwargs):
            prompts.append(kwargs.get('context') or '');return real(*args,**kwargs)
        with patch.object(self.manager,'start',side_effect=start):
            flow=self.complete_flow(self.engine.create(task['id'],dict(data,id=uuid.uuid4().hex,validation=['python3','-m','unittest','app'])))
        self.assertEqual((flow['status'],flow['retries']),('awaiting_approval',0),'nothing is broken, so nothing is sent back')
        self.assertEqual(w.validation_result(flow),'empty')
        self.assertEqual([w.NO_TESTS_TEXT in p for p in prompts],[False,False,False,True,True],'only the test and review AI are told')
        self.assertIn('실행된 테스트 0건 (통과로 세지 않음)',str(task_report.build(self.store,task['id'])))
        self.assertIsNone(w.validation_result(dict(flow,verified_digest='other code')))

    def test_validation_result_follows_the_command(self):
        task,flow,data=self.flow();self.assertIsNone(w.validation_result(flow))
        flow=self.complete_flow(flow);self.assertEqual(w.validation_result(flow),'pass')
        task,flow,data=self.flow();self.engine.pause(flow['id'],cancel=True)
        flow=self.complete_flow(self.engine.create(task['id'],dict(data,id=uuid.uuid4().hex,validation=['python3','-c','raise SystemExit(5)'])))
        self.assertEqual((flow['status'],w.validation_result(flow)),('paused','fail'),'exit code 5 alone is a failure')

    def test_preparation_runs_read_only_and_automatically_hands_off_to_plan(self):
        from tests.test_team_preparation import BRIEF
        task,old,data=self.flow()
        self.engine.pause(old['id'],cancel=True)
        data=dict(data,id=uuid.uuid4().hex,preparation=True)
        flow=self.engine.create(task['id'],data)
        self.assertEqual(flow['stage'],'preparation')
        real_answers=w.answers
        def answer(store,identifier,*args,**kwargs):
            current=w.detail(self.store,flow['id'])
            if current['stage']=='preparation':return json.dumps(BRIEF)
            return real_answers(store,identifier,*args,**kwargs)
        with patch.object(w,'answers',side_effect=answer):
            deadline=time.monotonic()+15
            while time.monotonic()<deadline:
                self.engine.tick(flow['id']);flow=w.detail(self.store,flow['id'])
                if flow['status'] not in w.ACTIVE:break
                time.sleep(.04)
        self.assertEqual(flow['status'],'awaiting_plan',flow)
        self.assertEqual([a['stage'] for a in flow['attempts']],['preparation','plan'])
        self.assertEqual(flow['preparation']['roles'][0]['name'],'Backend')
        self.assertEqual((self.project/'app.py').read_text(),'ANSWER=0\n')
        self.assertIn('Return 42',self.engine._context(flow))
        restarted=w.Engine(self.store,self.manager);self.addCleanup(restarted.stop)
        self.assertEqual(w.detail(self.store,flow['id'])['preparation'],flow['preparation'])
        self.engine.plan(flow['id'],dict(revision=flow['plan_revision'],text=flow['plan'],approve=True))
        result=self.complete_flow(flow)
        self.assertEqual(result['status'],'awaiting_approval',result)

    def run_preparation(self,brief):
        task,old,data=self.flow();self.engine.pause(old['id'],cancel=True)
        flow=self.engine.create(task['id'],dict(data,id=uuid.uuid4().hex,preparation=True))
        real_answers=w.answers
        def answer(store,identifier,*args,**kwargs):
            if w.detail(self.store,flow['id'])['stage']=='preparation':return json.dumps(brief)
            return real_answers(store,identifier,*args,**kwargs)
        patcher=patch.object(w,'answers',side_effect=answer);patcher.start();self.addCleanup(patcher.stop)
        return self.settle(flow)

    def settle(self,flow):
        deadline=time.monotonic()+15
        while time.monotonic()<deadline:
            self.engine.tick(flow['id']);flow=w.detail(self.store,flow['id'])
            if flow['status'] not in w.ACTIVE:return flow
            time.sleep(.04)
        self.fail('flow timeout '+repr(flow))

    def test_preparation_questions_wait_for_answers_which_reach_the_design(self):
        from tests.test_team_preparation import BRIEF
        questions=['로그인 방식은?',dict(question='저장소는?',options=['SQLite','Postgres'],reason='배포 방식이 달라짐')]
        flow=self.run_preparation(dict(BRIEF,questions=questions))
        self.assertEqual((flow['status'],flow['stage'],flow['questions_pending']),('paused','plan',True),flow)
        self.assertEqual([a['stage'] for a in flow['attempts']],['preparation'])      # design has not started
        self.assertEqual(flow['preparation']['questions'],['로그인 방식은?','저장소는?'])
        blank=dict(choice='',detail='')
        for bad in (dict(answers=[blank],extra='',proceed=True),                      # one answer per question
                    dict(answers=[blank,dict(choice='MySQL',detail='')],extra='',proceed=True),   # not an offered option
                    dict(answers=[blank,blank],extra='',proceed='yes'),dict(answers=[blank,blank],proceed=True),
                    dict(answers=[blank,dict(choice='SQLite')],extra='',proceed=True)):
            with self.assertRaises((ValueError,c.Conflict)):self.engine.answer(flow['id'],bad)
        self.assertNotIn('answers',w.detail(self.store,flow['id']))
        saved=self.engine.answer(flow['id'],dict(answers=[dict(choice='',detail=' 이메일 링크 '),dict(choice='SQLite',detail='')],extra='',proceed=False))
        self.assertEqual((saved['status'],saved['answers']['items'][0]['detail']),('paused','이메일 링크'))
        going=self.engine.answer(flow['id'],dict(answers=[dict(choice='',detail='이메일 링크'),dict(choice=w.DEFERRED,detail='')],extra='외부 서비스 금지',proceed=True))
        self.assertEqual((going['status'],going.get('questions_pending')),('running',None))
        context=self.engine._context(going)
        for text in ('사용자 결정 답변','1. 로그인 방식은?','답: 이메일 링크','답: 보류','추가 지시: 외부 서비스 금지','미확정으로 남기세요'):
            self.assertIn(text,context)
        flow=self.settle(going)
        self.assertEqual((flow['status'],[a['stage'] for a in flow['attempts']]),('awaiting_plan',['preparation','plan']),flow)
        with self.assertRaises(c.Conflict):                                           # no longer waiting: save only
            self.engine.answer(flow['id'],dict(answers=[blank,blank],extra='',proceed=True))
        self.assertEqual(self.engine.answer(flow['id'],dict(answers=[blank,blank],extra='',proceed=False))['status'],'awaiting_plan')

    def test_questions_can_be_skipped_with_resume_and_no_questions_means_no_pause(self):
        from tests.test_team_preparation import BRIEF
        flow=self.run_preparation(dict(BRIEF,questions=['로그인 방식은?']))
        self.assertTrue(flow['questions_pending'])
        resumed=self.engine.resume(flow['id'],{})
        self.assertEqual((resumed['status'],resumed.get('questions_pending')),('running',None))
        self.assertNotIn('사용자 결정 답변',self.engine._context(resumed))
        self.assertEqual(self.settle(resumed)['status'],'awaiting_plan')
        plain=self.run_preparation(BRIEF)
        self.assertEqual((plain['status'],plain.get('questions_pending')),('awaiting_plan',None))
        with self.assertRaises(ValueError):self.engine.answer(plain['id'],dict(answers=[],extra='',proceed=False))

    def test_invalid_preparation_pauses_before_design(self):
        task,old,data=self.flow();self.engine.pause(old['id'],cancel=True)
        flow=self.engine.create(task['id'],dict(data,id=uuid.uuid4().hex,preparation=True))
        deadline=time.monotonic()+15
        while time.monotonic()<deadline:
            with patch.object(w,'answers',return_value='invalid JSON'):
                self.engine.tick(flow['id'])
            flow=w.detail(self.store,flow['id'])
            if flow['status'] not in w.ACTIVE:break
            time.sleep(.04)
        self.assertEqual(flow['status'],'paused')
        self.assertEqual(flow['stage'],'preparation')
        self.assertEqual(len(flow['attempts']),1)
        resumed=self.engine.resume(flow['id'],{'assignment':flow['roles']['plan']})
        self.assertEqual(resumed['stage'],'preparation')
        self.assertEqual(resumed['status'],'running')

    def test_preparation_tool_is_delivered_to_selected_stage_and_reported(self):
        import copy
        from tests.test_team_preparation import BRIEF
        from kanban import tool_registry, capabilities
        source=self.project.parent/'skill';source.mkdir();(source/'SKILL.md').write_text('Check the answer equals 42. Report evidence.')
        metadata=dict(name='answer-review',version='1.0',kind='skill',source='test fixture',license='MIT',hosts=['codex'],capabilities=['answer-check'],permissions=['project.read'],dependencies=[],entrypoint=[])
        tool=tool_registry.register(self.store,dict(directory=str(source),metadata=metadata));tool_registry.install(self.store,tool['id'],True)
        combo=dict(host='codex',host_version='1.0',model='qa',device='main',auth='configured',permissions=['project.read'])
        for stage in ('metadata','connection','task'):capabilities.record(self.store,tool['id'],combo,stage,'passed','fixture check')
        brief=copy.deepcopy(BRIEF);brief['tools']=[dict(role='review',capability='answer-check',reason='Independent answer check',required=True)]
        _,old,data=self.flow();self.engine.pause(old['id'],cancel=True)
        flow=self.engine.create(old['task_id'],dict(data,id=uuid.uuid4().hex,preparation=True))
        real_answers=w.answers
        def answer(store,identifier,*args,**kwargs):
            return json.dumps(brief) if w.detail(self.store,flow['id'])['stage']=='preparation' else real_answers(store,identifier,*args,**kwargs)
        with patch.object(w,'answers',side_effect=answer),patch.object(capabilities,'host_version',return_value='1.0'):
            result=self.complete_flow(flow)
        self.assertEqual(result['status'],'awaiting_approval',result)
        self.assertEqual(result['preparation']['tool_selection']['decisions'][0]['selection']['release_id'],tool['id'])
        self.assertEqual(result['tool_report'][0]['status'],'instructions_delivered')
        review=r.detail(self.store,result['attempts'][-1]['run_id'])
        self.assertEqual(json.loads(review['manifest_snapshot'])['selections'][0]['release_id'],tool['id'])
        self.assertEqual((self.project/'app.py').read_text(),'ANSWER=0\n')

    def test_environment_failure_pauses_without_code_repair(self):
        _,flow,_=self.flow();identifier=uuid.uuid4().hex
        flow.update(stage='validate',current_run=identifier,max_retries=2)
        self.engine._save(flow)
        failure=dict(id=identifier,status='failed',failure_kind='validation_environment',error='Gradle lock socket denied')
        with patch.object(r,'detail',return_value=failure),patch.object(self.engine,'_retry') as retry:
            self.engine.tick(flow['id']);retry.assert_not_called()
        state=w.detail(self.store,flow['id'])
        self.assertEqual(state['status'],'paused');self.assertEqual(state['retries'],0)

    def test_plan_approval_is_versioned_durable_and_required(self):
        task,flow,_=self.flow()
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            self.engine.tick(flow['id']);state=w.detail(self.store,flow['id'])
            if state['status']=='awaiting_plan':break
            time.sleep(.04)
        self.assertEqual(state['status'],'awaiting_plan')
        self.engine.tick(flow['id'])
        self.assertEqual(len(r.listing(self.store,task['id'])),1)
        self.assertEqual((self.project/'app.py').read_text(),'ANSWER=0\n')
        first=state['plan_revision']
        saved=self.engine.plan(flow['id'],dict(revision=first,text='순서: 1. 구현 2. 테스트. 완료 조건: ANSWER=42',approve=False))
        with self.assertRaises(c.Conflict):self.engine.plan(flow['id'],dict(revision=first,text='다른 창의 계획',approve=True))
        engine=w.Engine(self.store,self.manager);self.addCleanup(engine.stop)
        self.assertEqual(w.detail(self.store,flow['id'])['status'],'awaiting_plan')
        with self.assertRaises(ValueError):engine.resume(flow['id'],{})
        approved=engine.plan(flow['id'],dict(revision=saved['plan_revision'],text=saved['plan'],approve=True))
        self.assertEqual(approved['approved_plan_revision'],approved['plan_revision'])
        self.assertEqual(len(approved['plan_versions']),3)
        self.assertIn('완료 조건',engine._context(approved))
        with self.assertRaises(c.Conflict):engine.plan(flow['id'],dict(revision=approved['plan_revision'],text='뒤늦은 수정',approve=False))

    def test_direct_instruction_and_diff_are_saved_and_isolated(self):
        task=self.task();data=dict(id=uuid.uuid4().hex,role='code',revision=1,mode='worktree',assignment=dict(tool='codex',model='qa',effort='medium'),instruction='추가 요구: ANSWER=42')
        run=self.manager.start(task['id'],data);done=self.wait(run)
        self.assertEqual(done['instruction'],'추가 요구: ANSWER=42')
        self.assertIn('추가 요구',done['handoff'])
        from kanban.workspace_artifacts import run_diff
        diff=run_diff(self.store,run['id']);self.assertIn('ANSWER=42',diff['patch'])
        self.assertEqual((self.project/'app.py').read_text(),'ANSWER=0\n')
        changed=dict(data,instruction='다른 요구')
        with self.assertRaises(c.Conflict):self.manager.start(task['id'],changed)

    def test_full_workflow_verified_apply_and_exact_snapshot(self):
        task,flow,data=self.flow();result=self.complete_flow(flow)
        self.assertEqual(result['status'],'awaiting_approval',result)
        self.assertEqual([a['stage'] for a in result['attempts']],[s for s in w.STAGES[1:] if s!='browser'])
        self.assertEqual((self.project/'app.py').read_text(),'ANSWER=0\n')
        self.assertEqual(self.engine.create(task['id'],data)['id'],flow['id'])
        evidence=self.engine.diff(flow['id']);self.assertIn('ANSWER=42',evidence['patch'])
        with self.assertRaises(c.Conflict):self.engine.apply(flow['id'],{'digest':'stale'})
        applied=self.engine.apply(flow['id'],{'digest':evidence['digest']})
        self.assertEqual(applied['status'],'applied');self.assertEqual((self.project/'app.py').read_text(),'ANSWER=42\n')

    def test_task_report_is_saved_as_markdown_and_html_and_does_not_block_the_apply(self):
        from kanban import task_report
        task,flow,data=self.flow()
        empty=task_report.build(self.store,task['id'])
        self.assertIn('## 목표',empty['markdown']);self.assertNotIn('## 변경 내용\n\n|',empty['markdown'])
        result=self.complete_flow(flow)
        self.assertEqual(result['status'],'awaiting_approval',result)
        paths=task_report.save(self.store,task['id'])
        self.assertEqual(set(paths),{'markdown','html'})
        self.assertEqual(Path(paths['markdown']).parent,self.project/'task-reports')
        text=Path(paths['markdown']).read_text()
        for expected in ('# QA — 작업 보고서','- **상태**: 변경 확인 필요','## 담당','## 작업 계획','사용자가 승인한 계획','## 변경 내용','| app.py | +1 | -1 |','+ANSWER=42','## 검증과 검수','python3 -m unittest test_app','- 검수 판단: 승인','## 실행 이력'):
            self.assertIn(expected,text)
        page=Path(paths['html']).read_text()
        self.assertTrue(page.startswith('<!doctype html>'));self.assertIn('<table>',page);self.assertIn('TASK REPORT',page)
        self.assertEqual(page.count('<script'),2);self.assertNotRegex(page,r'(src|href)="(?!#)[^"]*"')
        evidence=self.engine.diff(flow['id'])
        applied=self.engine.apply(flow['id'],{'digest':evidence['digest']})   # the report folder is not "the original changed"
        self.assertEqual(applied['status'],'applied')
        self.assertIn('- **상태**: 원본 반영 완료',task_report.build(self.store,task['id'])['markdown'])
        with self.assertRaises(ValueError):task_report.questions_page(self.store,task['id'])
        with self.assertRaises(ValueError):task_report.save(self.store,uuid.uuid4().hex)

    def test_question_form_and_report_carry_the_questions_and_saved_answers(self):
        from kanban import task_report
        from tests.test_team_preparation import BRIEF
        flow=self.run_preparation(dict(BRIEF,questions=[dict(question='저장소는 <b>?',options=['SQLite','Postgres'],reason='배포가 달라짐'),'기한은?']))
        self.engine.answer(flow['id'],dict(answers=[dict(choice='SQLite',detail='단일 파일'),dict(choice='',detail='')],extra='',proceed=False))
        paths=task_report.save(self.store,flow['task_id'])
        self.assertEqual(set(paths),{'markdown','html','questions'})
        text=Path(paths['markdown']).read_text()
        for expected in ('## 결정 질문과 답변','- 선택지: SQLite / Postgres','- 답: SQLite / 단일 파일','- 답: 미응답 (승인으로 처리하지 않음)','## 작업 준비'):
            self.assertIn(expected,text)
        form=Path(paths['questions']).read_text()
        self.assertIn('결정이 필요한 질문 2개',form);self.assertIn('value="Postgres"',form);self.assertIn('저장소는 &lt;b&gt;?',form)
        self.assertNotIn('<b>?',form);self.assertIn('>단일 파일</textarea>',form);self.assertIn('답변 전체 복사',form)

    def test_revision_request_reruns_verification_before_apply(self):
        task,flow,_=self.flow();data=dict(id=uuid.uuid4().hex,revision=1,validation=['python3','-m','unittest','test_app'],max_retries=0,max_runs=12)
        with self.assertRaises(c.Conflict):self.engine.revise(flow['id'],{'feedback':'아직 검증 전'})
        verified=self.complete_flow(flow);self.assertEqual(verified['status'],'awaiting_approval',verified)
        first=self.engine.diff(flow['id']);runs_before=len(r.listing(self.store,task['id']))
        for bad in ({},{'feedback':''},{'feedback':'x'*5001},{'feedback':'ok','extra':1},{'feedback':3}):
            with self.assertRaises(ValueError,msg=str(bad)):self.engine.revise(flow['id'],bad)
        self.assertEqual(w.detail(self.store,flow['id'])['status'],'awaiting_approval')
        from kanban.execution_router import Router
        router=Router(self.store,self.manager,None,self.engine)
        with self.assertRaises(ValueError):router.action(flow['id'],{'action':'revise'})
        revised=router.action(flow['id'],{'action':'revise','feedback':'주석을 한 줄 추가해줘'})
        self.assertEqual((revised['status'],revised['stage'],revised['verified_digest'],revised['review']),('running','code',None,None))
        self.assertEqual(revised['revisions'][0]['text'],'주석을 한 줄 추가해줘');self.assertEqual(revised['revisions'][0]['digest'],first['digest'])
        self.assertIn('주석을 한 줄 추가해줘',self.engine._context(revised))
        with self.assertRaises(ValueError):self.engine.apply(flow['id'],{'digest':first['digest']})
        with self.assertRaises(c.Conflict):self.engine.revise(flow['id'],{'feedback':'두 번 누름'})
        self.assertEqual((self.project/'app.py').read_text(),'ANSWER=0\n')
        again=self.complete_flow(revised);self.assertEqual(again['status'],'awaiting_approval',again)
        self.assertEqual([a['stage'] for a in again['attempts']][-4:],['code','validate','test','review'])
        self.assertEqual(len(r.listing(self.store,task['id'])),runs_before+4)
        self.assertEqual(again['approved_plan_revision'],verified['approved_plan_revision'],'the approved plan is kept')
        second=self.engine.diff(flow['id']);self.assertIn('# revised',second['patch']);self.assertNotEqual(second['digest'],first['digest'])
        with self.assertRaises(c.Conflict):self.engine.apply(flow['id'],{'digest':first['digest']})
        self.assertEqual(self.engine.apply(flow['id'],{'digest':second['digest']})['status'],'applied')
        self.assertEqual((self.project/'app.py').read_text(),'ANSWER=42\n# revised\n')
        with self.assertRaises(c.Conflict):self.engine.revise(flow['id'],{'feedback':'반영 후'})

    def test_revision_request_respects_run_budget_and_survives_restart(self):
        task,flow,_=self.flow();verified=self.complete_flow(flow)
        with self.store.connect() as db:
            state=json.loads(db.execute('SELECT document FROM workspace_flows WHERE id=?',(flow['id'],)).fetchone()[0]);state['max_runs']=len(r.listing(self.store,task['id']))
            db.execute('UPDATE workspace_flows SET document=? WHERE id=?',(json.dumps(state),flow['id']))
        with self.assertRaises(ValueError):self.engine.revise(flow['id'],{'feedback':'예산 없음'})
        self.assertEqual(w.detail(self.store,flow['id'])['status'],'awaiting_approval')
        with self.store.connect() as db:
            state['max_runs']=20;db.execute('UPDATE workspace_flows SET document=? WHERE id=?',(json.dumps(state),flow['id']))
        self.engine.revise(flow['id'],{'feedback':'재시작 뒤에도 이어져야 함'})
        engine=w.Engine(self.store,self.manager);self.addCleanup(engine.stop)
        reopened=w.detail(self.store,flow['id']);self.assertEqual((reopened['status'],reopened['stage']),('paused','code'),'a restart never re-runs work on its own')
        self.assertIn('재시작 뒤에도',reopened['feedback']);self.assertEqual(len(r.listing(self.store,task['id'])),len(verified['attempts']),'no run was started by the restart')
        self.engine=engine;resumed=engine.resume(flow['id'],{});self.assertEqual(self.complete_flow(resumed)['status'],'awaiting_approval')
        self.assertIn('# revised',engine.diff(flow['id'])['patch'])

    def test_new_project_preparation_failure_can_resume_and_apply(self):
        project = self.root / 'new-project'; project.mkdir()
        (project / 'app.py').write_text('ANSWER=0\n')
        (project / 'test_app.py').write_text((self.project / 'test_app.py').read_text())
        self.board = self.store.create_board('New', str(project))
        _, flow, _ = self.flow()
        # Fail before Git initialization, then resume the same workflow.
        (project / '.git').write_text('broken fixture')
        paused = self.complete_flow(flow)
        self.assertEqual(paused['status'], 'paused', paused)
        (project / '.git').unlink()
        self.engine.resume(flow['id'], {})
        result = self.complete_flow(flow)
        self.assertEqual(result['status'], 'awaiting_approval', result)
        self.assertEqual((project / 'app.py').read_text(), 'ANSWER=0\n')
        diff = self.engine.diff(flow['id'])
        applied = self.engine.apply(flow['id'], {'digest': diff['digest']})
        self.assertEqual(applied['status'], 'applied')
        self.assertEqual((project / 'app.py').read_text(), 'ANSWER=42\n')

    def test_patch_generation_drift_is_not_applied(self):
        _,flow,_=self.flow();result=self.complete_flow(flow);self.assertEqual(result['status'],'awaiting_approval')
        evidence=self.engine.diff(flow['id']);real=w.patch_bytes
        def mutate(run):
            patch=real(run);(Path(run['workspace'])/'app.py').write_text('ANSWER=43\n');return patch
        with patch.object(w,'patch_bytes',side_effect=mutate),self.assertRaises(c.Conflict):self.engine.apply(flow['id'],{'digest':evidence['digest']})
        self.assertEqual((self.project/'app.py').read_text(),'ANSWER=0\n')

    def test_original_changes_never_overwritten(self):
        _,flow,_=self.flow();result=self.complete_flow(flow);self.assertEqual(result['status'],'awaiting_approval',result)
        (self.project/'input.txt').write_text('user changed')
        with self.assertRaises(c.Conflict):self.engine.apply(flow['id'],{'digest':self.engine.diff(flow['id'])['digest']})
        self.assertEqual((self.project/'input.txt').read_text(),'user changed')

    def test_drift_and_protected_tests_stop_the_pipeline(self):
        _,flow,_=self.flow()
        deadline=time.monotonic()+10
        while time.monotonic()<deadline:
            self.engine.tick(flow['id']);state=w.detail(self.store,flow['id'])
            if state['status']=='awaiting_plan':
                state=self.engine.plan(state['id'],dict(revision=state['plan_revision'],text=state['plan'],approve=True))
            if state['stage']=='code' and not state['current_run']:break
            time.sleep(.03)
        parent=r.detail(self.store,state['parent']);(Path(parent['workspace'])/'test_app.py').write_text('pass\n')
        result=self.complete_flow(flow);self.assertEqual(result['status'],'paused',result)
        self.assertIn('테스트',result['error'])

    def test_pause_restart_and_model_override(self):
        task,flow,_=self.flow();self.engine.tick(flow['id']);self.engine.pause(flow['id'])
        while self.manager.children:time.sleep(.03)
        self.assertEqual(w.detail(self.store,flow['id'])['status'],'paused')
        with self.assertRaises(c.Conflict):c.update(self.store,task['id'],dict(revision=1,archived=True))
        resumed=self.engine.resume(flow['id'],{'assignment':dict(tool='codex',model='qa',effort='medium')})
        self.assertEqual(resumed['status'],'running')
        engine=w.Engine(self.store,self.manager);self.addCleanup(engine.stop)
        self.assertEqual(w.detail(self.store,flow['id'])['status'],'paused')
        engine.pause(flow['id'],cancel=True)

    def test_parallel_slots_and_handoff_preserve_worktree(self):
        self.manager.configure({'parallelism':2})
        # Fake sleeping runs use distinct worktrees. Same task is still exclusive.
        for name in ('codex','claude'):(self.bin/name).write_text('#!'+sys.executable+'\nimport sys,time;sys.stdin.read();time.sleep(5)\n')
        one,_=self.start(self.task(),'worktree');two,_=self.start(self.task(),'worktree')
        with self.assertRaises(c.Conflict):self.start(self.task())
        for item in (one,two):self.manager.stop_run(item['id'])
        self.wait(one);self.wait(two)

    def test_quota_handoff_keeps_workspace_and_changes_only_current_role(self):
        for name in ('codex','claude'):
            (self.bin/name).write_text('#!'+sys.executable+'\nimport json;print(json.dumps({"type":"turn.failed","error":{"code":"insufficient_quota"}}))\n')
        task,flow,_=self.flow();result=self.complete_flow(flow)
        self.assertEqual(result['status'],'needs_model',result)
        first=r.detail(self.store,result['parent'])
        for name in ('codex','claude'):(self.bin/name).write_text('#!'+sys.executable+'\n'+FLOW_FAKE)
        self.engine.resume(flow['id'],{'assignment':dict(tool='codex',model='qa',effort='medium')})
        result=self.complete_flow(flow);self.assertEqual(result['status'],'awaiting_approval',result)
        last=r.detail(self.store,result['parent']);self.assertEqual(first['workspace'],last['workspace'])
        self.assertEqual(len(result['attempts']),6)

    def test_review_uses_final_answer_not_intermediate_commentary(self):
        task=self.task();run,_=self.start(task);self.wait(run)
        r.append(self.store,run['id'],'stdout',json.dumps({'type':'assistant','message':{'content':[{'type':'text','text':'검수 중입니다.'}]}})+'\n')
        r.append(self.store,run['id'],'stdout',json.dumps({'type':'assistant','message':{'content':[{'type':'text','text':'{"approved":true,"summary":"확인"}'}]}})+'\n')
        self.assertTrue(json.loads(answers(self.store,run['id'],final_only=True))['approved'])

    def test_ollama_files_cannot_escape_or_write_readonly(self):
        outside=self.root/'secret';outside.write_text('secret')
        (self.project/'escape').symlink_to(self.root,target_is_directory=True)
        files=Files(self.project,True)
        for path in ('../secret','/etc/passwd','escape/secret','.git/config'):
            with self.assertRaises((OSError,ValueError)):files.read(path)
        with self.assertRaises(ValueError):Files(self.project,False).call('write_file',{'path':'x','content':'no'})
        files.call('write_file',{'path':'ok','content':'hello'});self.assertEqual(files.read('ok'),'hello')

    def test_validation_sandbox_denies_home_write_and_network(self):
        import tempfile
        with tempfile.TemporaryDirectory() as tmp:
            marker=Path.home()/('.kanban-denied-'+uuid.uuid4().hex)
            code='from pathlib import Path; Path('+repr(str(marker))+').write_text("no")'
            proc=subprocess.run(['/usr/bin/sandbox-exec','-p',profile(self.project,tmp),sys.executable,'-c',code],cwd=self.project,capture_output=True)
            self.assertNotEqual(proc.returncode,0);self.assertFalse(marker.exists())
            # No network sockets, including loopback, from validation commands.
            network=subprocess.run(['/usr/bin/sandbox-exec','-p',profile(self.project,tmp),sys.executable,'-c','import socket;socket.socket().bind(("127.0.0.1",0))'],capture_output=True)
            self.assertNotEqual(network.returncode,0)

# Inherited tests have their own fake CLI assumptions. Run those in their original module.
for name in list(vars(fixture.ExecutionTests)):
    if name.startswith('test_') and name not in vars(WorkflowTests):setattr(WorkflowTests,name,None)


class FlowHardeningTests(unittest.TestCase):
    task=fixture.ExecutionTests.task
    flow=WorkflowTests.flow
    complete_flow=WorkflowTests.complete_flow
    def setUp(self):
        fixture.ExecutionTests.setUp(self)
        for name in ('claude','codex'):(self.bin/name).write_text('#!'+sys.executable+'\n'+FLOW_FAKE)
        (self.project/'app.py').write_text('ANSWER=0\n')
        (self.project/'test_app.py').write_text('import unittest\nfrom app import ANSWER\nclass Check(unittest.TestCase):\n def test_answer(self): self.assertEqual(ANSWER,42)\n')
        r.git(self.project,'add','.');r.git(self.project,'commit','-m','validation fixture')
        self.engine=w.Engine(self.store,self.manager);self.addCleanup(self.engine.stop)

    def test_single_tester_rejection_is_not_success(self):
        task,flow,_=self.flow()
        real_answers=w.answers
        def answer(store,identifier,*args,**kwargs):
            if r.detail(self.store,identifier)['role']=='test':return json.dumps({'approved':False,'summary':'3 tests fail'})
            return real_answers(store,identifier,*args,**kwargs)
        with patch.object(w,'answers',side_effect=answer):flow=self.complete_flow(flow)
        self.assertEqual(flow['status'],'paused',flow)
        self.assertNotIn('review',[a['stage'] for a in flow['attempts']])
        self.assertIn('3 tests fail',flow['feedback'])

    def unverified_flow(self,stage,engine_patch=True):
        """Run until the given stage answers "no defect, but I could not check the browser"."""
        task,flow,_=self.flow();real_answers=w.answers
        verdict=dict(verdict='unverified',summary='No defect found',findings=[],unverified=[dict(item='Mobile layout',reason='No browser',how='Open the page'),'Clipboard'])
        def answer(store,identifier,*args,**kwargs):
            if r.detail(self.store,identifier)['role']==stage:return json.dumps(verdict)
            return real_answers(store,identifier,*args,**kwargs)
        with patch.object(w,'answers',side_effect=answer):return task,self.complete_flow(flow)

    def test_unverified_test_waits_for_the_user_and_never_reimplements(self):
        task,flow=self.unverified_flow('test');pending=flow['unverified_pending']
        self.assertEqual((flow['status'],flow['stage'],flow['retries'],flow.get('restart_code')),('paused','test',0,None))
        self.assertEqual([a['stage'] for a in flow['attempts']].count('code'),1)
        self.assertEqual([i['item'] for i in pending['result']['unverified']],['Mobile layout','Clipboard'])
        ok=dict(result='ok',note='');good=dict(pending=pending['id'],items=[dict(ok,note='390px 확인'),ok])
        for bad in ({},dict(good,extra=1),dict(good,items='x'),dict(good,items=[ok,dict(result='',note='')]),dict(good,items=[ok,dict(result='problem',note=' ')]),dict(good,items=[ok,dict(result='ok',note=3)])):
            with self.assertRaises(ValueError,msg=str(bad)):self.engine.confirm(flow['id'],bad)
        for stale in (dict(good,pending='0'*32),dict(good,items=[ok])):
            with self.assertRaises(c.Conflict):self.engine.confirm(flow['id'],stale)
        self.assertEqual(w.detail(self.store,flow['id'])['unverified_pending'],pending,'a rejected request changes nothing')
        engine=w.Engine(self.store,self.manager);self.addCleanup(engine.stop);self.engine=engine
        from kanban.execution_router import Router
        state=Router(self.store,self.manager,None,engine).action(flow['id'],dict(good,action='confirm'))
        self.assertEqual((state['status'],state['stage']),('running','review'));self.assertNotIn('unverified_pending',state)
        context=engine._context(state);self.assertIn('Mobile layout / 메모: 390px 확인',context);self.assertIn('Clipboard',context)
        with self.assertRaises(c.Conflict):engine.confirm(flow['id'],good)
        done=self.complete_flow(state);self.assertEqual(done['status'],'awaiting_approval',done)
        self.assertEqual([a['stage'] for a in done['attempts']],['plan','code','validate','test','review'])
        self.assertEqual(engine.apply(flow['id'],{'digest':engine.diff(flow['id'])['digest']})['status'],'applied')

    def test_unverified_review_confirmed_by_the_user_can_be_applied_and_is_reported(self):
        from kanban import task_report
        task,flow=self.unverified_flow('review')
        self.assertEqual((flow['status'],flow['stage']),('paused','review'))
        with self.assertRaises(ValueError):self.engine.apply(flow['id'],{'digest':flow['verified_digest']})
        self.assertIn('직접 확인 대기',task_report.build(self.store,task['id'])['markdown'])
        ok=dict(result='ok',note='');state=self.engine.confirm(flow['id'],dict(pending=flow['unverified_pending']['id'],items=[ok,ok]))
        self.assertEqual(state['status'],'awaiting_approval');self.assertTrue(state['review']['approved']);self.assertTrue(state['review']['confirmed_by_user'])
        self.assertEqual(state['review']['verdict'],'unverified','the record keeps what the AI actually said')
        text=task_report.build(self.store,task['id'])['markdown'];self.assertIn('사용자가 직접 확인한 항목',text);self.assertIn('이상 없음: Mobile layout',text)
        self.assertEqual(self.engine.apply(flow['id'],{'digest':flow['verified_digest']})['status'],'applied')

    def test_problem_found_by_the_user_goes_back_to_code_and_drops_old_confirmations(self):
        task,flow=self.unverified_flow('review')
        items=[dict(result='ok',note=''),dict(result='problem',note='붙여넣기가 안 됨')]
        state=self.engine.confirm(flow['id'],dict(pending=flow['unverified_pending']['id'],items=items))
        self.assertEqual((state['status'],state['stage'],state['verified_digest'],state['review']),('running','code',None,None))
        self.assertIn('Clipboard: 붙여넣기가 안 됨',state['feedback']);self.assertNotIn('Mobile layout',state['feedback'])
        done=self.complete_flow(state);self.assertEqual(done['status'],'awaiting_approval',done)
        self.assertIn('# revised',self.engine.diff(flow['id'])['patch'])
        self.assertEqual(w.confirmed(done),[],'a confirmation only counts for the code it was made on')

    def test_confirmation_is_refused_when_the_workspace_changed_or_no_runs_are_left(self):
        task,flow=self.unverified_flow('test');ok=dict(result='ok',note='');data=dict(pending=flow['unverified_pending']['id'],items=[ok,ok])
        limited=dict(flow,max_runs=len(flow['attempts']));self.engine._save(limited)
        with self.assertRaises(ValueError):self.engine.confirm(flow['id'],data)
        self.engine._save(dict(limited,max_runs=12))
        workspace=Path(r.detail(self.store,flow['parent'])['workspace']);(workspace/'app.py').write_text('ANSWER=43\n')
        with self.assertRaises(c.Conflict):self.engine.confirm(flow['id'],data)
        self.assertIn('unverified_pending',w.detail(self.store,flow['id']))

    def rejected_flow(self,stage,**extra):
        """The first answer of `stage` finds a medium defect and no retry is left; every later answer is the fixture's."""
        task,flow,_=self.flow();real=w.answers;used=[]
        verdict=dict(verdict='fail',summary='AI가 본 문제',findings=[dict(title='이메일 처리',file='app.py:1',severity='medium',evidence='근거',reproduction='재현')],unverified=[]);verdict.update(extra)
        def answer(store,identifier,*args,**kwargs):
            if not used and r.detail(self.store,identifier)['role']==stage:used.append(1);return json.dumps(verdict)
            return real(store,identifier,*args,**kwargs)
        with patch.object(w,'answers',side_effect=answer):return task,self.complete_flow(flow)

    def test_user_can_leave_the_remaining_findings_and_the_review_still_runs(self):
        from kanban import evaluations,task_report
        from kanban.execution_router import Router
        task,flow=self.rejected_flow('test');pending=flow['rejected_pending']
        self.assertEqual((flow['status'],flow['stage'],flow['restart_code']),('paused','test',True))
        for bad in ({},dict(pending=pending['id'],extra=1)):
            with self.assertRaises(ValueError):self.engine.accept(flow['id'],bad)
        with self.assertRaises(c.Conflict):self.engine.accept(flow['id'],dict(pending='0'*32))
        self.engine._save(dict(flow,max_runs=len(flow['attempts'])))
        with self.assertRaises(ValueError):self.engine.accept(flow['id'],dict(pending=pending['id']))
        self.engine._save(dict(flow,max_seconds=0))
        with self.assertRaises(ValueError):self.engine.accept(flow['id'],dict(pending=pending['id']))
        self.engine._save(flow)
        state=Router(self.store,self.manager,None,self.engine).action(flow['id'],dict(action='accept',pending=pending['id']))
        self.assertEqual((state['status'],state['stage']),('running','review'));self.assertNotIn('restart_code',state);self.assertNotIn('rejected_pending',state)
        context=self.engine._context(state);self.assertIn('[medium · 사용자가 그대로 두기로 결정] 이메일 처리 (app.py:1)',context);self.assertIn('fail의 이유로 삼지 마세요',context);self.assertIn('그대로 두기로 결정: 이메일 처리',context)
        with self.assertRaises(c.Conflict):self.engine.accept(flow['id'],dict(pending=pending['id']))
        done=self.complete_flow(state);self.assertEqual(done['status'],'awaiting_approval',done)
        self.assertEqual([a['stage'] for a in done['attempts']],['plan','code','validate','test','review'])
        self.assertTrue(w.accepted(done),'a tool comparison must not count this as passed by the AI alone')
        self.assertIn('[중간 · 사용자가 결정] 이메일 처리',task_report.build(self.store,task['id'])['markdown'])
        self.assertEqual(self.engine.apply(flow['id'],{'digest':done['verified_digest']})['status'],'applied')

    def test_accepted_review_waits_for_approval_and_items_never_checked_are_still_asked(self):
        from kanban import task_report
        task,flow=self.rejected_flow('review')
        with self.assertRaises(ValueError):self.engine.apply(flow['id'],{'digest':flow['verified_digest']})
        state=self.engine.accept(flow['id'],dict(pending=flow['rejected_pending']['id']))
        self.assertEqual((state['status'],state['review']['approved'],state['review']['verdict'],state['review']['accepted_by_user']),('awaiting_approval',True,'fail',True))
        self.assertIn('사용자가 남은 지적을 그대로 두기로 결정',task_report.build(self.store,task['id'])['markdown'])
        self.engine.pause(flow['id'],cancel=True)
        task,flow=self.rejected_flow('review',findings=[],unverified=[dict(item='휴대폰 표시')])
        state=self.engine.accept(flow['id'],dict(pending=flow['rejected_pending']['id']))
        self.assertEqual((state['status'],state['notes'][0]['title']),('paused','AI가 본 문제'));self.assertNotIn('결함은 찾지 못했',state['error'])
        state=self.engine.confirm(flow['id'],dict(pending=state['unverified_pending']['id'],items=[dict(result='ok',note='')]))
        self.assertEqual((state['status'],state['review']['accepted_by_user']),('awaiting_approval',True))

    def test_failed_command_or_changed_code_cannot_be_accepted(self):
        task,flow=self.rejected_flow('test');data=dict(pending=flow['rejected_pending']['id'])
        self.engine._save(dict(flow,validation_result=dict(flow['validation_result'],result='fail')))
        with self.assertRaises(c.Conflict):self.engine.accept(flow['id'],data)
        self.engine._save(flow)
        workspace=Path(r.detail(self.store,flow['parent'])['workspace']);(workspace/'app.py').write_text('ANSWER=43\n')
        with self.assertRaises(c.Conflict):self.engine.accept(flow['id'],data)
        state=self.engine.resume(flow['id'],{});self.assertEqual(state['stage'],'code');self.assertNotIn('rejected_pending',state)
        self.engine.pause(flow['id'],cancel=True)
        task,flow,request=self.flow();self.engine.pause(flow['id'],cancel=True)
        flow=self.complete_flow(self.engine.create(task['id'],dict(request,id=uuid.uuid4().hex,validation=['python3','-c','raise SystemExit(1)'])))
        self.assertEqual((flow['status'],flow['stage']),('paused','validate'));self.assertNotIn('rejected_pending',flow)

    def test_resume_asks_the_ai_to_judge_the_same_stage_again(self):
        task,flow=self.unverified_flow('test');state=self.engine.resume(flow['id'],{})
        self.assertEqual((state['stage'],state['status']),('test','running'));self.assertNotIn('unverified_pending',state)
        done=self.complete_flow(state);self.assertEqual(done['status'],'awaiting_approval',done)
        self.assertEqual([a['stage'] for a in done['attempts']],['plan','code','validate','test','test','review'])

    def test_failed_run_without_workspace_keeps_previous_parent(self):
        task,flow,_=self.flow()
        flow=self.complete_flow(flow);parent=flow['parent']
        self.assertTrue(r.detail(self.store,parent)['workspace'])
        state=w.detail(self.store,flow['id']);state.update(status='running',stage='test',current_run='f'*32)
        with self.store.connect() as db:
            row=dict(db.execute('SELECT * FROM workspace_runs WHERE id=?',(parent,)).fetchone())
            row.update(id='f'*32,role='test',status='failed',workspace='',base_commit='')
            db.execute('INSERT INTO workspace_runs('+','.join(row)+') VALUES ('+','.join('?'*len(row))+')',tuple(row.values()))
        self.engine._save(state);self.engine.tick(flow['id'])
        state=w.detail(self.store,flow['id'])
        self.assertEqual(state['status'],'paused');self.assertEqual(state['parent'],parent)

    def test_budget_counts_parallel_overlap_once(self):
        rows=[dict(created_at='2026-01-01T00:00:00+00:00',finished_at='2026-01-01T00:10:00+00:00'),
              dict(created_at='2026-01-01T00:02:00+00:00',finished_at='2026-01-01T00:08:00+00:00'),
              dict(created_at='2026-01-01T00:20:00+00:00',finished_at='2026-01-01T00:25:00+00:00')]
        self.assertEqual(w.busy_seconds(rows),900)

    def test_resume_assignment_keeps_additional_members(self):
        task,flow,_=self.flow()
        state=w.detail(self.store,flow['id'])
        extra=dict(tool='claude',model='qa',effort='medium')
        state['roles']['review']=dict(state['roles']['review'],additional=[extra]);state.update(status='paused',stage='review',current_run=None)
        self.engine._save(state)
        state=self.engine.resume(flow['id'],dict(assignment=dict(tool='claude',model='qa',effort='medium')))
        self.assertEqual(state['roles']['review']['tool'],'claude');self.assertEqual(state['roles']['review']['additional'],[extra])

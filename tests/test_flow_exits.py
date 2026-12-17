"""A flow never ends in a state the user cannot leave, and an unreadable answer is not a code defect."""
import json
import os
import subprocess
import threading
import time
import unittest
import uuid
from pathlib import Path
from unittest.mock import patch

import tests.test_workflows as base
from kanban import collaboration as c, execution_worker, executions as r, policies, polling, task_report, workflows as w
from kanban.parallel_reviews import notes, parse
from kanban.workspace_artifacts import capture, patch_bytes

PASS = {'verdict': 'pass', 'summary': 'ok', 'findings': [], 'unverified': []}


class FlowExitTests(base.WorkflowTests):
    def edit(self, flow, **values):
        state = dict(w.detail(self.store, flow['id']), **values)
        return self.engine._save(state)

    # --- verdicts ---

    def test_a_verdict_is_found_inside_sentences(self):
        text = json.dumps(PASS)
        for raw in (text, '확인을 마쳤습니다.\n```json\n' + text + '\n```', '```\n' + text + '\n```\n이상입니다.', 'app {x} 확인: ' + text, text + '\n' + text):
            self.assertEqual(parse(raw)['verdict'], 'pass', raw)
        for raw in ('통과입니다.', '', '{"summary":"x"}', text + '\n' + json.dumps(dict(PASS, verdict='fail')), '{"verdict":"pass"'):
            with self.assertRaises(ValueError, msg=raw):
                parse(raw)

    def test_an_unreadable_verdict_is_asked_again_then_pauses_without_touching_the_code(self):
        task, flow, _ = self.flow()
        replies, prompts, start = ['이상 없습니다.', json.dumps(PASS), '좋습니다.', '좋습니다!'], [], self.manager.start
        real = w.answers

        def answer(store, identifier, *args, **kwargs):
            run = r.detail(store, identifier)
            return replies.pop(0) if kwargs.get('final_only') and run['role'] in ('test', 'review') else real(store, identifier, *args, **kwargs)

        def record(*args, **kwargs):
            prompts.append(kwargs['context'])
            return start(*args, **kwargs)
        with patch.object(w, 'answers', side_effect=answer), patch.object(self.manager, 'start', side_effect=record):
            flow = self.complete_flow(flow)
        self.assertEqual([a['stage'] for a in flow['attempts']], ['plan', 'code', 'validate', 'test', 'test', 'review', 'review'])
        self.assertEqual((flow['status'], flow['stage'], flow['retries'], flow.get('restart_code')), ('paused', 'review', 0, None), flow)
        self.assertEqual(['판정 JSON을 읽지 못했습니다' in text for text in prompts], [False, False, False, False, True, False, True])
        resumed = self.complete_flow(self.engine.resume(flow['id'], {}))
        self.assertEqual(resumed['status'], 'awaiting_approval', resumed)

    # --- what the code AI is told ---

    def test_the_end_of_long_output_reaches_the_code_step(self):
        task, old, data = self.flow()
        self.engine.pause(old['id'], cancel=True)
        script = 'import sys,time\nfor i in range(150):\n print("line",i,flush=True);time.sleep(.004)\nprint("\\x1b[31mREAL FAILURE\\x1b[0m");sys.exit(1)'
        flow = self.engine.create(task['id'], dict(data, id=uuid.uuid4().hex, validation=['python3', '-c', script]))
        flow = self.complete_flow(flow)
        self.assertEqual(flow['status'], 'paused')
        self.assertTrue(flow['feedback'].startswith('종료 코드 1\nline 0'), flow['feedback'][:80])
        self.assertTrue(flow['feedback'].rstrip().endswith('\nREAL FAILURE'), flow['feedback'][-80:])
        run = flow['attempts'][-1]['run_id']
        r.append(self.store, run, 'stdout', 'x' * 50000 + '\nlast line\n')
        self.assertEqual(r.tail(self.store, run, 100), 'last line\n')

    # --- minor findings ---

    def test_minor_findings_wait_for_the_user_instead_of_using_up_retries(self):
        task, flow, _ = self.flow()
        finding = lambda title, severity: dict(title=title, file='app.py:1', severity=severity, evidence='근거 ' + title, reproduction='재현 ' + title)
        reject = lambda *found: json.dumps(dict(PASS, verdict='fail', summary='요약', findings=list(found)), ensure_ascii=False)
        rare, wrong, style = finding('드문 입력', 'low'), finding('틀린 값', 'medium'), finding('표현', 'low')
        flow = self.edit(flow, max_retries=1)
        # Round 1 has a real defect next to a minor one; after the fix only minor ones are left.
        replies, prompts, start, real = [reject(wrong, rare), reject(rare), reject(rare, style)], [], self.manager.start, w.answers

        def answer(store, identifier, *args, **kwargs):
            run = r.detail(store, identifier)
            return replies.pop(0) if replies and kwargs.get('final_only') and run['role'] in ('test', 'review') else real(store, identifier, *args, **kwargs)

        def record(*args, **kwargs):
            prompts.append((args[1]['role'], kwargs['context']))
            return start(*args, **kwargs)
        with patch.object(w, 'answers', side_effect=answer), patch.object(self.manager, 'start', side_effect=record):
            flow = self.complete_flow(flow)
        self.assertEqual((flow['status'], flow['retries']), ('awaiting_approval', 1), flow)
        self.assertEqual([a['stage'] for a in flow['attempts']], ['plan', 'code', 'validate', 'test', 'code', 'validate', 'test', 'review'])
        self.assertEqual([(n['title'], n['stage']) for n in notes(flow)], [('드문 입력', 'test'), ('표현', 'review')], 'listed once')
        fix = [text for role, text in prompts if role == 'code'][1]
        self.assertIn('low인 지적은 고치지 말고', fix)
        review = [text for role, text in prompts if role == 'review'][0]
        self.assertIn('[low] 드문 입력 (app.py:1)', review)
        self.assertIn('심각도 기준', review)
        self.assertIn('[낮음] 드문 입력 — app.py:1: 근거 드문 입력', str(task_report.build(self.store, task['id'])))
        # Choosing to fix them is an ordinary revision request; the old notes belong to the old code.
        flow = self.engine.revise(flow['id'], {'feedback': '드문 입력도 고쳐 주세요.'})
        self.assertEqual(notes(flow), [])
        self.assertNotIn('low인 지적은', flow['feedback'])

    # --- work copies ---

    def test_a_work_copy_that_could_not_be_made_does_not_block_the_next_attempt(self):
        task, flow, _ = self.flow()
        run_id = uuid.uuid4().hex
        with patch.object(self.manager, 'worker_command', ['/usr/bin/true']):
            self.manager.start(task['id'], dict(id=run_id, role='plan', revision=1, mode='worktree', assignment=flow['roles']['plan']), flow_id=flow['id'])
        real = r.git

        def slow(project, *args, timeout=15):
            if args[:2] == ('worktree', 'add'):
                real(project, *args, timeout=timeout)
                raise subprocess.TimeoutExpired('git', timeout)
            return real(project, *args, timeout=timeout)
        with patch.object(r, 'git', side_effect=slow), self.assertRaises(ValueError):
            execution_worker.prepare(self.store, r.detail(self.store, run_id))
        run = r.detail(self.store, run_id)
        self.assertEqual((run['workspace'], run['base_commit']), ('', None))
        self.assertFalse((self.manager.root / run_id).exists())
        self.assertNotIn(run_id, real(self.project, 'worktree', 'list'))
        self.assertFalse(w.workspace_ready(dict(run, status='interrupted', workspace=str(self.project), delivery='{}')), 'never reached the AI')
        self.assertFalse(w.workspace_ready(dict(run, status='succeeded', workspace=str(self.root / 'gone'))))
        deadline = time.monotonic() + 5
        while run_id in self.manager.children and time.monotonic() < deadline:
            time.sleep(.02)
        r.finish(self.store, run_id, 'failed', error='x')
        flow = self.edit(flow, current_run=run_id, pending_run=None, status='running')
        self.engine.tick(flow['id'])
        paused = w.detail(self.store, flow['id'])
        self.assertEqual((paused['status'], paused['parent']), ('paused', None))
        self.assertEqual(self.complete_flow(self.engine.resume(flow['id'], {}))['status'], 'awaiting_approval')

    # --- interrupted apply ---

    def interrupted(self, applied):
        task, flow, _ = self.flow()
        flow = self.complete_flow(flow)
        run = r.detail(self.store, flow['parent'])
        path = self.engine._artifact(flow['id'], '', patch_bytes(run))
        if applied:
            subprocess.run(['git', '-C', str(self.project), 'apply', path], check=True)
        self.edit(flow, status='applying', patch_file=path)
        self.engine = w.Engine(self.store, self.manager)
        self.addCleanup(self.engine.stop)
        self.assertEqual(w.detail(self.store, flow['id'])['status'], 'needs_review')
        return flow['id']

    def test_an_interrupted_apply_can_be_settled_only_as_what_the_original_shows(self):
        flow = self.interrupted(applied=False)
        for bad in ({}, {'result': 'done'}, {'result': 'applied', 'x': 1}):
            with self.assertRaises(ValueError):
                self.engine.settle(flow, bad)
        with self.assertRaises(c.Conflict):
            self.engine.settle(flow, {'result': 'applied'})
        from kanban.execution_router import Router
        ready = Router(self.store, self.manager, None, self.engine).action(flow, {'action': 'settle', 'result': 'retry'})
        self.assertEqual((ready['status'], ready['settled']['found']), ('awaiting_approval', 'absent'))
        self.assertEqual(self.engine.apply(flow, {'digest': self.engine.diff(flow)['digest']})['status'], 'applied')
        self.assertEqual((self.project / 'app.py').read_text(), 'ANSWER=42\n')
        with self.assertRaises(c.Conflict):
            self.engine.settle(flow, {'result': 'cancelled'})

    def test_a_change_that_did_arrive_is_marked_applied(self):
        flow = self.interrupted(applied=True)
        with self.assertRaises(c.Conflict):
            self.engine.settle(flow, {'result': 'retry'})
        self.assertEqual(self.engine.settle(flow, {'result': 'applied'})['status'], 'applied')

    def test_an_interrupted_apply_can_be_closed(self):
        self.assertEqual(self.engine.settle(self.interrupted(applied=False), {'result': 'cancelled'})['status'], 'cancelled')

    # --- revisions ---

    def test_an_unfinished_revision_can_return_to_the_approved_version(self):
        task, flow, _ = self.flow()
        first = self.complete_flow(flow)
        with self.assertRaises(c.Conflict):
            self.engine.restore(flow['id'], {})
        self.engine.revise(flow['id'], {'feedback': '주석 추가'})
        with self.assertRaises(c.Conflict):
            self.engine.restore(flow['id'], {})
        deadline = time.monotonic() + 15
        while w.detail(self.store, flow['id'])['stage'] == 'code' and time.monotonic() < deadline:
            self.engine.tick(flow['id'])
            time.sleep(.03)
        self.engine.pause(flow['id'])
        run = r.detail(self.store, first['parent'])
        Path(run['workspace'], 'extra.txt').write_text('new')
        self.assertNotEqual(capture(run['workspace'])['digest'], first['verified_digest'])
        while self.manager.children and time.monotonic() < deadline:
            time.sleep(.03)
        self.edit(flow, budget_exhausted=True)
        back = self.engine.restore(flow['id'], {})
        self.assertEqual((back['status'], back['verified_digest'], back['review']), ('awaiting_approval', first['verified_digest'], first['review']))
        self.assertIn('extra.txt', Path(back['discarded_patch']).read_text())
        self.assertEqual(self.engine.apply(flow['id'], {'digest': first['verified_digest']})['status'], 'applied')
        self.assertEqual((self.project / 'app.py').read_text(), 'ANSWER=42\n')

    def test_a_revision_needs_enough_time_left(self):
        task, flow, _ = self.flow()
        flow = self.complete_flow(flow)
        with patch.object(w, 'busy_seconds', return_value=1700), self.assertRaises(ValueError):
            self.engine.revise(flow['id'], {'feedback': '조금만'})
        self.assertEqual(w.detail(self.store, flow['id'])['status'], 'awaiting_approval')

    # --- imported rules, polling, Git settings ---

    def test_an_imported_draft_can_be_discarded(self):
        (self.project / 'AGENTS.md').write_text('rule')
        task = self.task()
        policies.preview(self.store, self.board['id'])
        self.assertTrue(policies.pending(self.store, self.board['id']))
        with self.assertRaises(ValueError):
            self.start(task)
        self.assertFalse(policies.discard(self.store, self.board['id'])['pending_draft'])
        self.assertFalse(policies.pending(self.store, self.board['id']))
        self.wait(self.start(task)[0])

    def test_polling_survives_a_database_error(self):
        calls, done = [], threading.Event()

        def step():
            calls.append(1)
            if len(calls) > 2:
                done.set()
            raise __import__('sqlite3').OperationalError('database is locked')
        with patch.object(self.engine, '_poll', side_effect=step), patch.object(polling.sys, 'stderr'):
            self.engine.start_polling()
            self.assertTrue(done.wait(10))
            self.assertTrue(self.engine.thread.is_alive())

    def test_the_patch_ignores_the_users_diff_settings(self):
        task, flow, _ = self.flow()
        flow = self.complete_flow(flow)
        for name, value in (('diff.noprefix', 'true'), ('diff.mnemonicPrefix', 'true'), ('color.ui', 'always')):
            with patch.dict(os.environ, {'GIT_CONFIG_COUNT': '1', 'GIT_CONFIG_KEY_0': name, 'GIT_CONFIG_VALUE_0': value}):
                patch_text = patch_bytes(r.detail(self.store, flow['parent']))
                subprocess.run(['git', '-C', str(self.project), 'apply', '--check', '-'], input=patch_text, check=True)


for name in dir(base.WorkflowTests):  # the shared fixture only, not its own tests
    if name.startswith('test_'):
        setattr(FlowExitTests, name, None)


def dict_stage(state, stage):
    state['stage'] = stage
    return state


class FactsTests(base.WorkflowTests):
    def test_stages_know_why_the_change_came_back(self):
        _, flow, _ = self.flow()
        state = dict(w.detail(self.store, flow['id']), stage='test', max_retries=3)
        fail = lambda title: json.dumps(dict(verdict='fail', summary='요약 ' + title, findings=[dict(title=title, evidence='근거 ' + title)]), ensure_ascii=False)
        self.engine._retry(state, fail('끝 줄바꿈'))
        self.assertNotIn('이전 판정', self.engine._context(dict(state, stage='code')))   # it is the feedback itself
        self.engine._retry(dict_stage(state, 'validate'), 'Ran 1 test FAILED')
        self.engine._retry(dict_stage(state, 'review'), fail('행이 사라짐'))
        code, test = self.engine._context(dict(state, stage='code')), self.engine._context(dict(state, stage='test'))
        self.assertIn('[테스트 담당] 요약 끝 줄바꿈', code)
        self.assertNotIn('[검수 담당]', code)
        self.assertLess(test.index('[테스트 담당]'), test.index('[검수 담당] 요약 행이 사라짐'))
        self.assertEqual([d['who'] for d in state['decisions']], ['테스트 담당', '검수 담당'])
        self.engine._send_back(state, '빈 행은 남겨 주세요', '사용자 수정 요청:\n')
        self.assertIn('[사용자] 빈 행은 남겨 주세요', self.engine._context(dict(state, stage='review')))
        self.assertNotIn('이전 판정', self.engine._context(dict(state, stage='plan')))

    def test_reviewers_are_told_what_the_program_checked(self):
        _, flow, _ = self.flow()
        state = self.complete_flow(flow)
        self.assertEqual(state['status'], 'awaiting_approval', state.get('error'))
        for stage in ('test', 'review'):
            text = self.engine._context(dict(state, stage=stage, feedback='테스트 담당의 답'))
            self.assertIn('종료 코드 0으로 끝났습니다', text)
            self.assertIn('python3 -m unittest test_app', text)
            self.assertIn('Ran 1 test', text)
            self.assertRegex(text, '바뀐 파일은 아래가 전부입니다.*\\n  수정 app.py\\n')
        workspace = Path(r.detail(self.store, state['parent'])['workspace'])
        (workspace / '새 파일.txt').write_text('x')
        (workspace / 'test_app.py').unlink()
        self.assertEqual(sorted(w.changed_files(r.detail(self.store, state['parent']))), [('A', '새 파일.txt'), ('D', 'test_app.py'), ('M', 'app.py')])
        # A result for other code, or a stage that edits, gets no such claim.
        self.assertNotIn('종료 코드 0으로', self.engine._context(dict(state, stage='review', verified_digest='other')))
        self.assertNotIn('프로그램이 직접 확인한 사실', self.engine._context(dict(state, stage='code')))


for _name in [name for name in dir(base.WorkflowTests) if name.startswith('test_')]:
    if _name not in FactsTests.__dict__:
        setattr(FactsTests, _name, None)

if __name__ == '__main__':
    unittest.main()

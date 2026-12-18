"""Real workflow engine with disposable repositories and stand-in reviewers."""
import json
import os
from pathlib import Path
import shutil
import unittest
import uuid

from kanban import browser_suite as suite, browser_check, executions, task_report
from tests import test_parallel_reviews


class RecoveryTests(unittest.TestCase):
    def setUp(self):
        case=test_parallel_reviews.ParallelReviewTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        self.case=case

    def start(self,mode='night',limit=20,validation=None):
        case=self.case
        _,flow=case.create()
        flow.update(automation=dict(mode=mode,events=[]), max_retries=1, max_runs=limit)
        if validation:
            flow['validation']=validation
        case.engine._save(flow)
        return flow

    def conflict(self,field='app.py:1',repeat=False):
        path=self.case.bin/'claude'
        issue=dict(file=field,title='Missing comment',severity='medium',evidence='Missing regression marker',reproduction='Read the first line')
        decision=dict(verdict='fail',summary='Missing marker',findings=[issue])
        condition="if '독립 담당' in prompt"
        if not repeat:
            condition+=" and '# repaired' not in pathlib.Path('app.py').read_text()"
        path.write_text(path.read_text().replace("if '--print' in sys.argv:",
            condition+':text=json.dumps('+repr(decision)+")\nif '--print' in sys.argv:"))
        path=self.case.bin/'codex'
        path.write_text(path.read_text().replace("text='계획 또는 실행 완료'",
            """if '구현 담당' in prompt and 'Missing marker' in prompt:pathlib.Path('app.py').write_text('ANSWER=42\\n# repaired\\n')
text='계획 또는 실행 완료'"""))

    def test_evidence_on_changed_file_retries_then_rechecks_without_apply(self):
        self.conflict()
        state,_=self.case.advance(self.start())
        self.assertEqual(state['status'],'awaiting_approval',state.get('error'))
        self.assertEqual(state['retries'],1)
        self.assertEqual(state['dispute_retry']['files'],['app.py'])
        self.assertNotEqual(state['dispute_retry']['digest'],state['verified_digest'])
        self.assertEqual(sum(a['stage']=='validate' for a in state['attempts']),2)
        self.assertTrue(state['parallel_group']['result']['approved'])
        self.assertEqual((self.case.project/'app.py').read_text(),'ANSWER=0\n')

    def test_small_budget_does_not_start_partial_repair(self):
        self.conflict()
        state,_=self.case.advance(self.start(limit=11))
        self.assertEqual(state['status'],'paused')
        self.assertIn('rejected_pending',state)
        self.assertNotIn('dispute_retry',state)

    def test_dispute_about_unmodified_file_pauses(self):
        self.conflict('test_app.py:4')
        state,_=self.case.advance(self.start())
        self.assertEqual(state['status'],'paused')
        self.assertNotIn('dispute_retry',state)

    def test_repeated_conflict_never_passes(self):
        self.conflict(repeat=True)
        state,_=self.case.advance(self.start())
        self.assertEqual(state['status'],'paused')
        self.assertTrue(state['rejected_pending']['result']['disagreement'])
        self.assertEqual(state['retries'],1)

    def test_selection_requires_opted_in_suite_and_automatic_mode(self):
        args=['python3','-m','unittest','tests.test_browser_sample']
        root=self.case.project
        state=dict(validation=args,automation=dict(mode='auto'))
        self.assertFalse(suite.selected(state,root))
        (root/'tests').mkdir()
        (root/'kanban').mkdir()
        (root/'kanban/browser_check.py').touch()
        test=root/'tests/test_browser_sample.py'
        test.write_text('KANBAN_TEST_SAMPLE_CHROME')
        self.assertTrue(suite.selected(state,root))
        self.assertFalse(suite.selected(dict(state,automation=dict(mode='assisted')),root))
        for command in (args+['more'],args[:3]+['tests.test_browser_../sample'],['python3','-c','x']):
            with self.assertRaises(ValueError):
                suite.command(command)
        test.unlink()
        test.symlink_to(root/'app.py')
        self.assertFalse(suite.selected(state,root))

    @unittest.skipUnless(any(os.access(p,os.X_OK) for p in browser_check.CHROME[:2]),'Google Chrome required')
    def test_sandboxed_chrome_evidence_reaches_both_groups(self):
        root=self.case.project
        shutil.copytree(Path(browser_check.__file__).parent,root/'kanban',ignore=shutil.ignore_patterns('__pycache__'))
        (root/'tests').mkdir()
        (root/'tests/__init__.py').touch()
        (root/'tests/test_browser_sample.py').write_text("""
import os, unittest, tempfile, socket
from pathlib import Path
from kanban import browser_check as b
class Sample(unittest.TestCase):
    @unittest.skipUnless(os.environ.get('KANBAN_TEST_SAMPLE_CHROME')=='1','requires opt-in')
    def test_actual_page(self):
        self.assertNotIn('PRIVATE_SENTINEL',os.environ)
        with socket.socket() as s:
            with self.assertRaises(PermissionError):
                s.connect(('127.0.0.1',1))
        with tempfile.TemporaryDirectory() as tmp:
            site=Path(tmp)
            (site/'index.html').write_text('<title>Actual</title><h1>Demo</h1>')
            report=b.check(site,None,dict(paths=['/index.html'],command=None,clicks=False),site/'out')
            self.assertEqual(report['pages'][0]['title'],'Actual')
            Path('disposable.txt').write_text('not kept')
""")
        executions.git(root,'add','.')
        executions.git(root,'commit','-m','browser fixture')
        from unittest.mock import patch
        with patch.dict(os.environ,PRIVATE_SENTINEL='secret'):
            flow=self.start(validation=['python3','-m','unittest','tests.test_browser_sample'])
            state,_=self.case.advance(flow)
        self.assertEqual(state['status'],'awaiting_approval',state.get('error'))
        for g in [*state['review_history'],state['parallel_group']]:
            self.assertIn('Google Chrome contexts: 1',g['context'])
            self.assertIn('KANBAN_TEST_SAMPLE_CHROME=1',g['context'])
        self.assertIn('Google Chrome contexts: 1',state['validation_result']['chrome_suite'])
        self.assertIn('Google Chrome 격리 시험',task_report.build(self.case.store,state['task_id'])['markdown'])
        self.assertNotIn('disposable.txt',self.case.engine.diff(flow['id'])['patch'])

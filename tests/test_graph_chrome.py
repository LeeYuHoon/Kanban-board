import os
import sys
import unittest
from unittest.mock import patch

from kanban import browser_check, graph_browser, task_graph as graph
from tests import test_task_graph as fixture


class GraphChromeTests(unittest.TestCase):
    @unittest.skipUnless(os.getenv('KANBAN_TEST_GRAPH_CHROME')=='1', '실제 Google Chrome 선택 시험')
    def test_overflow_repairs_only_page_and_checks_again(self):
        case=fixture.GraphTests()
        case.setUp()
        self.addCleanup(case.doCleanups)
        fake=fixture.FAKE.replace("text=json.dumps", """ if 'NODE_A' in prompt:
  page='<p>OK</p>' if '가로 넘침' in prompt else '<p style="width:4000px">Overflow</p>'
  pathlib.Path('index.html').write_text(page)
if '통합 목표와 프로그램 검증 결과' in prompt:assert 'Google Chrome 화면 검사 결과' in prompt and '/index.html' in prompt
text=json.dumps""")
        for tool in ('codex','claude'):
            (case.bin/tool).write_text('#!'+sys.executable+'\n'+fake)
        data=case.data()
        data['nodes'][0]['files'].append('index.html')
        data['nodes'][1]['goal']+=' FIX_B'
        data['browser']=dict(paths=['/index.html'],command=None,clicks=False)
        plan=case.graphs.create(data)
        case.graphs.start(plan['id'],autonomous=True)
        result=case.drive(plan)
        self.assertEqual(result['status'],'awaiting_apply',result.get('error'))
        self.assertEqual([r['node'] for r in result['repairs']],['a'])
        self.assertIn('가로 넘침',result['repairs'][0]['reason'])
        self.assertTrue(result['chrome_result']['passed'])
        self.assertNotEqual(result['repairs'][0]['chrome_run'],result['chrome_result']['run_id'])
        self.assertEqual(result['chrome_result']['digest'],result['integration_digest'])
        self.assertFalse((case.project/'index.html').exists())
        with case.store.connect() as db:
            runs=db.execute("SELECT role,validation_args,handoff FROM workspace_runs WHERE task_id=? ORDER BY rowid",(result['integration_task'],)).fetchall()
        self.assertEqual([r['role'] for r in runs],['test','test','review'])
        self.assertIn('index.html',runs[1]['validation_args'])
        self.assertIn('Google Chrome 화면 검사 결과',runs[2]['handoff'])

    def setUp(self):
        self.state=dict(browser=dict(paths=['/index.html'],command=None),integration_digest='abc',
                        nodes=[dict(id='page',files=['index.html']),dict(id='other',files=['other.js'])])
        self.run=dict(status='succeeded',id='test')
        self.pages=[dict(path='/index.html',viewport=view[0],notes=[],problems=[],
                         measured=dict(screen=view[1],content=view[1])) for view in browser_check.VIEWPORTS]

    def test_incomplete_or_missing_results_block_approval(self):
        for report in (None,{},dict(skipped='no HTML',passed=True,pages=[]),
                       dict(passed=True,pages=self.pages[:1]),dict(passed=True,pages=[{}]),
                       dict(passed=False,pages=self.pages)):
            with self.subTest(report=report),patch.object(browser_check,'load',return_value=report):
                with self.assertRaises(ValueError):
                    graph_browser.evaluate(None,self.state,self.run)
        self.assertNotIn('chrome_result',self.state)

    def test_console_error_cannot_choose_a_different_owner(self):
        self.pages[0]['notes']=['브라우저 오류: CSP blocked other.js']
        with patch.object(browser_check,'load',return_value=dict(passed=True,pages=self.pages)):
            errors,paths=graph_browser.evaluate(None,self.state,self.run)
        self.assertIn('CSP',errors[0])
        self.assertFalse(self.state['chrome_result']['passed'])
        self.assertEqual(graph_browser.static_owner(self.state,paths,graph.covers),'page')

    def test_ambiguous_or_dynamic_routes_have_no_owner(self):
        owner=lambda paths:graph_browser.static_owner(self.state,paths,graph.covers)
        self.assertIsNone(owner(['/index.html','/other.js']))
        self.assertIsNone(owner(['/index.html','/unknown.html']))
        self.assertIsNone(owner(['/%2e%2e/index.html']))
        self.state['nodes'][1]['files'].append('*.html')
        self.assertIsNone(owner(['/index.html']))
        self.state['browser']['command']=['python3','server.py']
        self.assertIsNone(owner(['/other.js']))

    def test_environment_failure_never_becomes_a_repair(self):
        self.run.update(status='failed',failure_kind='validation_environment')
        with patch.object(browser_check,'load',return_value=dict(passed=False,pages=self.pages)):
            with self.assertRaisesRegex(ValueError,'실행 환경'):
                graph_browser.evaluate(None,self.state,self.run)

    def test_internal_browser_settings_are_rejected(self):
        with self.assertRaisesRegex(ValueError,'브라우저'):
            graph.definition(dict(task_id='task',nodes=[],validation=[],max_parallel=2,
                                  max_replans=1,max_seconds=120,browser=dict(self.state['browser'],followup='folds')))

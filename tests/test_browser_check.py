"""The browser check with the really installed Chrome. No model is called."""
import http.server
from pathlib import Path
import sys
import threading
import unittest
import uuid
from unittest.mock import patch

import tests.test_executions as fixture
from kanban import browser_check as b, collaboration as c, execution_worker, executions as r, workflows as w, workspace_overview
from kanban.workspace_artifacts import capture
import tests.test_workflows as flows

HEAD = '<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>%s</title>'
AUTO = dict(paths=[], command=None)


class ConfigTests(unittest.TestCase):
    def test_settings_are_validated(self):
        self.assertIsNone(b.config(None))
        self.assertEqual(b.config(dict(paths=['/a', '/a', '/b?x=1#y'], command=None))['paths'], ['/a', '/b?x=1#y'])
        self.assertEqual(b.config(dict(paths=[], command=['python3', 'app.py', '{port}']))['command'][0], 'python3')
        for bad in ({}, dict(paths=[]), dict(paths='/', command=None), dict(paths=['index.html'], command=None), dict(paths=['//evil.example'], command=None),
                    dict(paths=['http://evil.example/'], command=None), dict(paths=['/a b'], command=None), dict(paths=['/'] * 6, command=None), dict(paths=[3], command=None),
                    dict(paths=[], command=['rm', '-rf']), dict(paths=[], command=[]), dict(paths=[], command=['gradle', 'run']), dict(paths=[], command=None, x=1)):
            with self.assertRaises(ValueError, msg=str(bad)):
                b.config(bad)

    def test_only_capture_names_can_be_read(self):
        store = type('S', (), dict(path=Path('/nonexistent/x.sqlite3')))
        for name in ('../report.json', 'report.json', '0-mobile.jpg/../../x', '', None):
            with self.assertRaises(ValueError):
                b.shot(store, 'a' * 32, name)


@unittest.skipUnless(b.chrome(), 'Chrome is not installed')
class BrowserTests(unittest.TestCase):
    task = fixture.ExecutionTests.task
    flow = flows.WorkflowTests.flow
    complete_flow = flows.WorkflowTests.complete_flow

    def setUp(self):
        fixture.ExecutionTests.setUp(self)
        for name in ('claude', 'codex'):
            (self.bin / name).write_text('#!' + sys.executable + '\n' + flows.FLOW_FAKE)
        (self.project / 'app.py').write_text('ANSWER=0\n')
        (self.project / 'test_app.py').write_text('import unittest\nfrom app import ANSWER\nclass Check(unittest.TestCase):\n def test_answer(self): self.assertEqual(ANSWER,42)\n')
        r.git(self.project, 'add', '.')
        r.git(self.project, 'commit', '-m', 'fixture')
        self.engine = w.Engine(self.store, self.manager)
        self.addCleanup(self.engine.stop)

    def site(self, **files):
        folder = self.root / ('site-' + uuid.uuid4().hex[:6])
        folder.mkdir()
        r.git(folder, 'init')
        for name, text in files.items():
            path = folder / name.replace('__', '/').replace('_html', '.html')
            path.parent.mkdir(exist_ok=True)
            path.write_text(text)
        return folder

    def check(self, folder, settings=AUTO):
        self.out = self.root / ('out-' + uuid.uuid4().hex[:6])
        return b.check(folder, None, b.config(settings), self.out)

    def test_a_good_page_passes_with_captures_at_both_sizes(self):
        folder = self.site(index_html=HEAD % '정상' + '<h1>안녕하세요</h1><script>setTimeout(()=>document.body.append("늦게 추가"),300)</script>', sub__page_html=HEAD % '둘' + '<p>둘째</p>')
        before = capture(folder)
        report = self.check(folder)
        self.assertTrue(report['passed'], report)
        self.assertEqual([(p['path'], p['viewport'], p['problems'], p['notes']) for p in report['pages']],
                         [('/index.html', 'desktop', [], []), ('/index.html', 'mobile', [], []), ('/sub/page.html', 'desktop', [], []), ('/sub/page.html', 'mobile', [], [])])
        self.assertEqual(report['pages'][0]['title'], '정상')
        for page in report['pages']:
            self.assertEqual((self.out / page['screenshot']).read_bytes()[:3], b'\xff\xd8\xff')
        self.assertEqual(capture(folder), before, 'the work copy is untouched')

    def test_certain_breakage_fails_and_the_rest_is_noted(self):
        broken = self.check(self.site(index_html=HEAD % 'x' + '<p>글</p><script>missing.call()</script>'))
        self.assertFalse(broken['passed'])
        self.assertIn('missing is not defined', broken['pages'][0]['problems'][0])
        self.assertIn('/index.html:1', broken['pages'][0]['problems'][0])
        self.assertIn('비어 있습니다', self.check(self.site(index_html=HEAD % 'x'))['pages'][0]['problems'][0])
        self.assertIn('404', self.check(self.site(index_html='x'), dict(paths=['/none.html'], command=None))['pages'][0]['problems'][0])
        noted = self.check(self.site(index_html='<!doctype html><meta charset="utf-8"><title>x</title><body style="margin:0"><div id="wide" style="width:3000px">넓음</div><img src="none.png"><script>console.error("살펴볼 것");alert("안녕")</script>'))
        self.assertTrue(noted['passed'], noted)
        notes = '\n'.join(noted['pages'][0]['notes'])
        for expected in ('가로로 1560px', 'div#wide', 'none.png', '콘솔 오류: 살펴볼 것', '대화상자'):
            self.assertIn(expected, notes)
        self.assertIn('viewport', '\n'.join(noted['pages'][1]['notes']))

    def test_frozen_page_is_reported_instead_of_hanging(self):
        real = b.Chrome.call

        def quick(browser, method, session=None, seconds=20, **params):
            return real(browser, method, session, min(seconds, 2), **params)
        with patch.object(b.Chrome, 'call', quick), patch.object(b, 'VIEWPORTS', b.VIEWPORTS[:1]):
            report = self.check(self.site(index_html=HEAD % 'x' + '<p>글</p><script>setTimeout(()=>{for(;;);},0)</script>'))
        self.assertFalse(report['passed'])
        self.assertIn('응답하지 않아', report['pages'][0]['problems'][0])

    def test_content_hidden_inside_a_box_is_noted(self):
        rows = ''.join('<p style="height:40px;margin:0">행 %d</p>' % i for i in range(1, 6))
        box = '<div class="%s" style="width:300px;height:120px;%s">%s</div>'
        page = (HEAD % 'x' + box % ('scroll', 'overflow:auto', rows) + box % ('cut', 'overflow:hidden', rows) + box % ('open', '', rows)
                + '<div class="wide" style="width:200px;overflow-x:auto"><div style="width:600px;display:flex"><span style="width:400px">왼쪽</span><span>오른쪽 열</span></div></div>')
        desktop, mobile = self.check(self.site(index_html=page))['pages']
        self.assertEqual(desktop['problems'] + mobile['problems'], [], 'hidden content is a note, never a failure')
        notes = [n for n in desktop['notes'] if '가려져' in n]
        self.assertEqual(len(notes), 3, notes)
        self.assertIn('안쪽 스크롤 영역 div.scroll에 80px가 가려져 캡처에 보이지 않습니다: “행 4”부터.', notes[0])
        self.assertIn('넘침을 자르는 영역 div.cut에 80px', notes[1])
        self.assertIn('“오른쪽 열”부터', notes[2])
        self.assertFalse([n for n in mobile['notes'] if 'div.wide' in n], 'sideways scrolling is the normal way to show a table on a phone')

    def test_deliberately_hidden_content_is_not_noted(self):
        line = 'style="width:200px;overflow:hidden;%s"'
        page = (HEAD % 'x' + '<h1>제목</h1><div ' + line % 'white-space:nowrap;text-overflow:ellipsis' + '>' + '긴 글 ' * 60 + '</div>'
                '<div ' + line % 'display:-webkit-box;-webkit-box-orient:vertical;-webkit-line-clamp:2' + '>' + '긴 글 ' * 60 + '</div>'
                '<div ' + line % 'height:0' + '>접힌 내용</div><span style="position:absolute;width:1px;height:1px;overflow:hidden">화면 낭독기용 안내 문구</span>'
                '<details><summary>더 보기</summary><div style="height:30px;overflow:auto"><p style="height:200px">가</p><p>나</p></div></details>'
                '<textarea style="height:30px">' + '줄\n' * 30 + '</textarea>'
                '<div style="width:200px;height:60px;overflow:hidden"><p>보임</p><div style="height:300px;background:#eee"></div></div>')
        for shown in self.check(self.site(index_html=page))['pages']:
            self.assertEqual(shown['notes'], [])

    def test_the_page_cannot_reach_the_internet_or_other_local_servers(self):
        hits = []

        class Other(http.server.BaseHTTPRequestHandler):
            def do_GET(handler):
                hits.append(handler.path)
                handler.send_response(200)
                handler.end_headers()

            def log_message(handler, *_):
                pass
        other = http.server.ThreadingHTTPServer(('127.0.0.1', 0), Other)
        threading.Thread(target=other.serve_forever, daemon=True).start()
        self.addCleanup(other.server_close)
        self.addCleanup(other.shutdown)
        local = 'http://127.0.0.1:%d/' % other.server_address[1]
        report = self.check(self.site(index_html=HEAD % 'x' + '<p>글</p><script src="https://cdn.example.com/lib.js"></script><script>fetch("%s",{mode:"no-cors"});lib.start()</script>' % local))
        self.assertEqual(hits, [])
        self.assertTrue(report['passed'], 'a blocked CDN says nothing about the code')
        notes = '\n'.join(report['pages'][0]['notes'])
        self.assertIn('https://cdn.example.com/lib.js', notes)
        self.assertIn(local, notes)
        self.assertIn('lib is not defined', notes)

    def test_hidden_and_outside_files_are_not_served(self):
        folder = self.site(index_html=HEAD % 'x' + '<p>글</p>', **{'.env': 'SECRET'})
        (self.root / 'outside.html').write_text('outside')
        (folder / 'link.html').symlink_to(self.root / 'outside.html')
        for path in ('/.env', '/.git/config', '/link.html', '/%2e%2e/outside.html', '/'):
            report = self.check(folder, dict(paths=[path], command=None))
            self.assertEqual(report['passed'], path == '/', path)

    def test_project_server_runs_on_a_private_copy(self):
        app = ('import http.server,os,sys\nopen("cache.db","w").write("x")\n'
               'class H(http.server.BaseHTTPRequestHandler):\n def do_GET(s):\n  s.send_response(200);s.send_header("Content-Type","text/html; charset=utf-8");s.end_headers();s.wfile.write("<title>서버</title><p>동작</p>".encode())\n'
               'print("listening",flush=True)\nhttp.server.HTTPServer(("127.0.0.1",int(sys.argv[1])),H).serve_forever()\n')
        folder = self.site(**{'app.py': app})
        report = self.check(folder, dict(paths=[], command=['python3', 'app.py', '{port}']))
        self.assertTrue(report['passed'], report)
        self.assertEqual(report['pages'][0]['title'], '서버')
        self.assertIn('listening', report['server_output'])
        self.assertFalse((folder / 'cache.db').exists())
        crashed = self.check(self.site(**{'app.py': 'raise SystemExit("설정 오류")'}), dict(paths=[], command=['python3', 'app.py']))
        self.assertFalse(crashed['passed'])
        self.assertIn('설정 오류', crashed['server_output'])
        with patch.object(b.Server.ready, '__defaults__', (1,)), self.assertRaises(b.Environment):
            self.check(self.site(**{'app.py': 'import time;time.sleep(60)'}), dict(paths=[], command=['python3', 'app.py']))

    def page_flow(self, html, **extra):
        (self.project / 'index.html').write_text('<!doctype html><title>이전</title><p>이전</p>')
        r.git(self.project, 'add', '.')
        r.git(self.project, 'commit', '-m', 'page')
        for name in ('claude', 'codex'):
            path = self.bin / name
            path.write_text(path.read_text().replace("if '구현 담당' in prompt and", 'if \'구현 담당\' in prompt:pathlib.Path("index.html").write_text(' + repr(html) + ")\nif '구현 담당' in prompt and", 1))
        task, old, data = self.flow()
        self.engine.pause(old['id'], cancel=True)
        return task, self.engine.create(task['id'], dict(data, id=uuid.uuid4().hex, browser=AUTO, **extra))

    def test_flow_checks_the_changed_page_and_hands_the_captures_to_the_reviewers(self):
        task, flow = self.page_flow(HEAD % '새 화면' + '<h1>새 화면</h1>')
        done = self.complete_flow(flow)
        self.assertEqual(done['status'], 'awaiting_approval', done)
        self.assertEqual([a['stage'] for a in done['attempts']], ['plan', 'code', 'validate', 'browser', 'test', 'review'])
        self.assertEqual([p['path'] for p in done['browser']['pages']], ['/index.html'] * 2)
        self.assertEqual(done['browser']['digest'], done['verified_digest'])
        attempts = {a['stage']: r.detail(self.store, a['run_id']) for a in done['attempts']}
        folder = str(b.folder(self.store, attempts['browser']['id']))
        for stage in ('test', 'review'):
            self.assertIn('제목: 새 화면', attempts[stage]['handoff'])
            self.assertIn(folder, attempts[stage]['handoff'])
            found = b.images(self.store, attempts[stage])
            self.assertEqual(found, [folder + '/0-desktop.jpg', folder + '/0-mobile.jpg'])
        with patch.object(execution_worker, 'executable', side_effect=lambda name: name):
            for tool, expected in (('codex', '--image=' + ','.join(found)), ('claude', folder)):
                self.assertIn(expected, execution_worker.command(dict(attempts['test'], tool=tool, images=found)))
        self.assertEqual(b.images(self.store, attempts['code']), [])
        from kanban import task_report
        self.assertIn('브라우저 확인', task_report.build(self.store, task['id'])['markdown'])

    def test_broken_page_goes_back_to_code_and_is_bounded(self):
        _, flow = self.page_flow(HEAD % 'x' + '<p>글</p><script>missing()</script>')
        done = self.complete_flow(flow)
        self.assertEqual((done['status'], done['stage'], done['restart_code']), ('paused', 'browser', True), done)
        self.assertIn('missing is not defined', done['feedback'])
        self.assertNotIn('test', [a['stage'] for a in done['attempts']], 'no AI is asked about a page that does not run')

    def test_a_check_that_cannot_run_never_changes_code(self):
        _, flow = self.page_flow(HEAD % 'x' + '<p>글</p>')
        with patch.dict('os.environ', KANBAN_CHROME='/nonexistent'):
            done = self.complete_flow(flow)
        self.assertEqual((done['status'], done['stage'], done.get('restart_code')), ('paused', 'browser', None), done)
        self.assertIn('Chrome을 찾지 못했습니다', done['error'])
        again = self.complete_flow(self.engine.resume(flow['id'], {}))
        self.assertEqual(again['status'], 'awaiting_approval', again)
        self.assertEqual([a['stage'] for a in again['attempts']].count('code'), 1)

    def test_creation_rules(self):
        task, old, data = self.flow()
        self.engine.pause(old['id'], cancel=True)
        make = lambda **v: self.engine.create(task['id'], dict(data, id=uuid.uuid4().hex, **v))
        with self.assertRaises(ValueError):
            make(browser=AUTO, max_runs=5)
        with self.assertRaises(ValueError):
            make(browser=dict(paths=['x'], command=None))
        with patch.dict('os.environ', KANBAN_CHROME='/nonexistent'), self.assertRaises(ValueError):
            make(browser=AUTO)
        self.assertNotIn('browser_check', make())

    def test_project_default_is_kept_when_only_the_command_is_saved(self):
        save = lambda **v: workspace_overview.save_project_settings(self.store, dict(board_id=self.board['id'], **v))
        self.assertEqual(save(validation=['pytest'], browser=AUTO)['browser'], AUTO)
        self.assertEqual(save(validation=None)['browser'], AUTO)
        with self.assertRaises(ValueError):
            save(validation=None, browser=dict(paths=['x'], command=None))
        self.assertIsNone(save(validation=None, browser=None)['browser'])


if __name__ == '__main__':
    unittest.main()

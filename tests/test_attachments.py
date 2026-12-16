import base64
import json
import threading
import unittest
import uuid
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

import tests.test_executions as fixture
from kanban import attachments as a, executions as r
from kanban.execution_auth import Access
from kanban.server import handler

PNG = b'\x89PNG\r\n\x1a\n' + b'first'
OTHER = b'\xff\xd8\xff' + b'second'


class AttachmentTests(unittest.TestCase):
    setUp = fixture.ExecutionTests.setUp
    task = fixture.ExecutionTests.task
    wait = fixture.ExecutionTests.wait

    def add(self, task, data=PNG):
        return a.save(self.store, dict(task_id=task['id'], data=base64.b64encode(data).decode()))['name']

    def run_with(self, task, names=None, **extra):
        data = dict(id=uuid.uuid4().hex, role='plan', revision=task['revision'], mode='read-only', instruction='이 화면을 봐줘', **extra)
        if names is not None:
            data['attachments'] = names
        return self.wait(self.manager.start(task['id'], data))

    def test_files_are_private_named_by_content_and_kept_per_task(self):
        task, other = self.task(), self.task()
        name = self.add(task)
        self.assertEqual(self.add(task), name)
        stored = a.path(self.store, task['id'], name)
        self.assertEqual((len(list(stored.parent.iterdir())), stored.stat().st_mode & 0o777, stored.parent.stat().st_mode & 0o777), (1, 0o600, 0o700))
        self.assertEqual(a.load(self.store, task['id'], name), (PNG, 'image/png'))
        for task_id, wanted in ((other['id'], name), (task['id'], '../' + name), (task['id'], '0' * 32 + '.png'), (task['id'], None), ('../x', name)):
            with self.assertRaises(ValueError):
                a.load(self.store, task_id, wanted)

    def test_only_images_of_a_sane_size(self):
        task = self.task()
        for data in (b'<svg onload=alert(1)>', b'', b'%PDF-1.4', PNG + b'x' * a.MAX_BYTES):
            with self.assertRaises(ValueError):
                self.add(task, data)
        for request in ({}, dict(task_id=task['id'], data=5), dict(task_id=task['id'], data='***'), dict(task_id=uuid.uuid4().hex, data='aGk=')):
            with self.assertRaises(ValueError):
                a.save(self.store, request)
        self.assertFalse(a.folder(self.store, task['id']).exists())

    def test_a_run_hands_its_images_to_the_ai_and_the_next_run_sees_them(self):
        for tool in ('codex', 'claude'):
            task = self.task(goal='worktree', tool=tool)   # the fake CLI writes its arguments for this word
            name = self.add(task)
            first = self.run_with(task, [name])
            self.assertEqual((first['status'], first['attachments']), ('succeeded', [name]))
            stored = str(a.path(self.store, task['id'], name))
            argv = json.loads((self.project / 'invocation.json').read_text())
            if tool == 'codex':
                self.assertIn('--image=' + stored, argv)
            else:
                self.assertEqual(argv[argv.index('--add-dir') + 1], str(Path(stored).parent))
            second = self.add(task, OTHER)
            self.run_with(task, [second], parent=first['id'])
            argv = json.loads((self.project / 'invocation.json').read_text())
            if tool == 'codex':
                self.assertIn('--image=%s,%s' % (a.path(self.store, task['id'], second), stored), argv)
            self.assertEqual(self.run_with(task)['attachments'], [])
            argv = json.loads((self.project / 'invocation.json').read_text())
            self.assertFalse([item for item in argv if item.startswith(('--image', '--add-dir'))])

    def test_the_prompt_names_own_and_earlier_images(self):
        task = self.task()
        one, two = self.add(task), self.add(task, OTHER)
        run = dict(task_id=task['id'], tool='claude', flow_id=None, attachments=[two])
        paths, text = a.handoff(self.store, run, dict(attachments=[one, two]))
        self.assertEqual([Path(item).name for item in paths], [two, one])
        self.assertLess(text.index('이번 지시에'), text.index('이전 실행에'))
        self.assertEqual(a.handoff(self.store, dict(run, flow_id='x'), None), ([], ''))
        self.assertEqual(a.handoff(self.store, dict(run, attachments=[]), None), ([], ''))

    def test_bad_lists_and_local_models_are_refused_before_a_run_exists(self):
        task = self.task()
        name = self.add(task)
        for names in ([], name, [name] * 6, ['0' * 32 + '.png'], [None]):
            with self.assertRaises(ValueError):
                self.run_with(task, names)
        with self.assertRaisesRegex(ValueError, 'Claude Code나 Codex'):
            a.check(self.store, task['id'], [name], 'ollama')
        self.assertEqual(r.listing(self.store, task['id']), [])

    def test_upload_needs_permission_and_only_this_route_takes_large_bodies(self):
        access = Access(self.root / 'capability.json', 0)
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler(self.store, runner=self.manager, access=access))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def request(method, path, data=None, cookie=''):
            connection = HTTPConnection('127.0.0.1', server.server_address[1])
            connection.request(method, path, json.dumps(data) if data else None, {'Content-Type': 'application/json', 'Cookie': cookie})
            response = connection.getresponse()
            result = response.status, response.read(), response
            connection.close()
            return result
        task = self.task()
        big = PNG + b'x' * 3000000
        body = dict(task_id=task['id'], data=base64.b64encode(big).decode())
        self.assertEqual(request('POST', '/api/execution/attachment', body)[0], 403)
        cookie = request('POST', '/api/execution/access', {'token': access.token})[2].getheader('Set-Cookie')
        status, value, _ = request('POST', '/api/execution/attachment', body, cookie)
        self.assertEqual(status, 200)
        status, data, response = request('GET', '/api/execution/attachment?task=%s&name=%s' % (task['id'], json.loads(value)['name']))
        self.assertEqual((status, data == big, response.getheader('Content-Type')), (200, True, 'image/png'))


if __name__ == '__main__':
    unittest.main()

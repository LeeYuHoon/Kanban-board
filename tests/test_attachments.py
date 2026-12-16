import base64
import io
import json
import sys
import threading
import unittest
import uuid
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import tests.test_executions as fixture
import tests.test_workflows as flows
from kanban import attachments as a, executions as r, ollama_worker, workspace_overview as overview
from kanban.execution_auth import Access
from kanban.server import handler

PNG = b'\x89PNG\r\n\x1a\n' + b'first'
OTHER = b'\xff\xd8\xff' + b'second'


class AttachmentTests(unittest.TestCase):
    setUp = fixture.ExecutionTests.setUp
    task = fixture.ExecutionTests.task
    wait = fixture.ExecutionTests.wait

    def add(self, data=PNG):
        return a.save(self.store, dict(data=base64.b64encode(data).decode()))['name']

    def run_with(self, task, instruction='이 화면을 봐줘', **extra):
        return self.wait(self.manager.start(task['id'], dict(id=uuid.uuid4().hex, role='plan', revision=task['revision'], mode='read-only', instruction=instruction, **extra)))

    def handed(self):
        """Names of the images in the last fake CLI call."""
        argv = json.loads((self.project / 'invocation.json').read_text())
        codex = [item for item in argv if item.startswith('--image=')]
        if codex:
            return [Path(item).stem for item in codex[0][8:].split(',')]
        return argv[argv.index('--add-dir') + 1] if '--add-dir' in argv else []

    def test_files_are_private_and_named_by_content(self):
        name = self.add()
        self.assertEqual(self.add(), name)
        stored = a.find(self.store, name)
        self.assertEqual((len(list(stored.parent.iterdir())), stored.stat().st_mode & 0o777, stored.parent.stat().st_mode & 0o777), (1, 0o600, 0o700))
        self.assertEqual(a.load(self.store, name), (PNG, 'image/png'))
        for wanted in ('../' + name, name + '.png', '0' * 16, '', None, '*' * 16):
            with self.assertRaises(ValueError):
                a.load(self.store, wanted)

    def test_only_images_of_a_sane_size(self):
        for data in (b'<svg onload=alert(1)>', b'', b'%PDF-1.4', PNG + b'x' * a.MAX_BYTES):
            with self.assertRaises(ValueError):
                self.add(data)
        for request in ({}, dict(data=5), dict(data='***'), dict(data='aGk=', name='x')):
            with self.assertRaises(ValueError):
                a.save(self.store, request)
        self.assertFalse(a.folder(self.store).exists())

    def test_goal_and_instruction_images_reach_the_ai_and_the_next_run(self):
        goal, asked, other = self.add(), self.add(OTHER), self.add(PNG + b'unrelated')
        task = self.task(goal='worktree [이미지 %s]' % goal)   # the fake CLI writes its arguments for this word
        first = self.run_with(task, '여기 [이미지 %s] 를 봐줘' % asked)
        self.assertEqual(first['status'], 'succeeded')
        self.assertEqual(self.handed(), [goal, asked])
        self.run_with(task, '이어서', parent=first['id'])
        self.assertEqual(self.handed(), [goal, asked])
        self.run_with(task, '새로')
        self.assertEqual(self.handed(), [goal])
        claude = self.task(goal='worktree', tool='claude')
        self.run_with(claude, '[이미지 %s]' % asked)
        self.assertNotIn(str(self.root), self.handed(), 'copies, not the folder with every image')
        self.assertFalse(Path(self.handed()).exists(), 'the copies go when the run ends')
        self.run_with(claude, '이미지 없음')
        self.assertEqual(self.handed(), [])
        self.assertTrue(a.find(self.store, other))

    def test_missing_and_surplus_images_are_admitted(self):
        many = [self.add(PNG + str(i).encode()) for i in range(a.MAX_IMAGES + 2)]
        copies, note, problem = a.deliver(self.store, ' '.join('[이미지 %s]' % name for name in ['0' * 16] + many), self.root / 'out')
        self.assertEqual(len(copies), a.MAX_IMAGES - 1)
        self.assertIn('4개는 전달하지 못했습니다', note)
        self.assertIn('4개', problem)
        task = self.task()
        run = self.run_with(task, '[이미지 %s]' % ('0' * 16))
        self.assertTrue([e for e in r.output(self.store, run['id'])['events'] if e['channel'] == 'system' and '전달하지 못했습니다' in e['text']])
        self.assertEqual(a.deliver(self.store, '[이미지 x] 글', self.root / 'none'), ([], '', ''))

    def test_research_gets_images_in_its_own_folder(self):
        name = self.add()
        args, text = a.equip(self.store, 'codex', ['codex', 'exec', 'resume', 's', '-'], '주제 [이미지 %s]' % name, self.root / 'r')
        self.assertEqual((args[:4], args[-1]), (['codex', 'exec', 'resume', 's'], '-'))
        self.assertIn(args[4][8:], text)
        self.assertTrue(args[4].startswith('--image=' + str(self.root / 'r')))
        self.assertEqual(a.equip(self.store, 'claude', ['claude'], '[이미지 %s]' % name, self.root / 'r')[0], ['claude'])
        self.assertEqual(a.equip(self.store, 'codex', ['codex', '-'], '글', self.root / 'q'), (['codex', '-'], '글'))

    def test_a_local_model_gets_images_only_when_it_can_see(self):
        self.add()
        picture = str(a.find(self.store, self.add()))
        for capabilities, seen in ((['completion', 'tools', 'vision'], True), (['completion', 'tools'], False)):
            calls = []

            def request(path, body):
                calls.append(body)
                return dict(capabilities=capabilities) if path == '/api/show' else dict(done=True, message=dict(role='assistant', content='ok'))
            with patch.object(ollama_worker, 'request', request), patch.object(ollama_worker, 'emit', lambda value: None), patch('sys.stdin', io.StringIO('질문')):
                ollama_worker.run('local', 'default', 'read', picture)
            message = calls[1]['messages'][0]
            self.assertEqual(('images' in message, '볼 수 없어' in message['content']), (seen, not seen))

    def test_summaries_do_not_show_the_number(self):
        self.task(goal='고쳐줘 [이미지 %s]' % self.add())
        self.assertEqual(overview.tasks(self.store)['tasks'][0]['summary'], '고쳐줘 [이미지]')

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
        big = PNG + b'x' * 3000000
        body = dict(data=base64.b64encode(big).decode())
        self.assertEqual(request('POST', '/api/execution/attachment', body)[0], 403)
        cookie = request('POST', '/api/execution/access', {'token': access.token})[2].getheader('Set-Cookie')
        status, value, _ = request('POST', '/api/execution/attachment', body, cookie)
        self.assertEqual(status, 200)
        status, data, response = request('GET', '/api/execution/attachment?name=' + json.loads(value)['name'])
        self.assertEqual((status, data == big, response.getheader('Content-Type')), (200, True, 'image/png'))


class FlowImageTests(flows.WorkflowTests):
    """Only the test below; the inherited ones run in their own module."""

    def test_every_stage_of_an_automatic_flow_gets_the_goal_and_plan_images(self):
        log = self.root / 'argv.log'
        for name in ('claude', 'codex'):
            (self.bin / name).write_text('#!' + sys.executable + '\nimport sys\nopen(%r,"a").write("\\t".join(sys.argv)+"\\n")\n' % str(log) + flows.FLOW_FAKE)
        goal, planned = [a.save(self.store, dict(data=base64.b64encode(PNG + extra).decode()))['name'] for extra in (b'goal', b'plan')]
        task, flow, _ = self.flow()
        with self.store.connect() as db:
            db.execute('UPDATE collaboration_tasks SET goal=goal||? WHERE id=?', (' [이미지 %s]' % goal, task['id']))
        real = self.engine.plan

        def plan(identifier, data):
            return real(identifier, dict(data, text=data['text'] + ' [이미지 %s]' % planned))
        with patch.object(self.engine, 'plan', side_effect=plan):
            self.assertEqual(self.complete_flow(flow)['status'], 'awaiting_approval')
        seen = [[mark in line for mark in (goal, planned)] for line in log.read_text().splitlines() if '--image=' in line]
        self.assertTrue(all(pair[0] for pair in seen), seen)
        self.assertGreaterEqual(len(seen), 4)
        self.assertFalse(seen[0][1], 'planning came first')
        self.assertTrue(all(pair[1] for pair in seen[-3:]), 'coding, testing and review follow the approved plan')


for name in dir(flows.WorkflowTests):
    if name.startswith('test_'):
        setattr(FlowImageTests, name, None)


if __name__ == '__main__':
    unittest.main()

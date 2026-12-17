import json
import plistlib
import subprocess
import sys
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

import tests.test_executions as fixture
import tests.test_workflows as flows
from kanban import executions as r, notifications as n, workflows as w
from kanban.store import now


class Shown:
    def __init__(self):
        self.sent, self.built, self.fail = [], 0, False

    def build(self):
        self.built += 1

    def send(self, messages, base):
        if self.fail:
            raise ValueError('표시 실패')
        self.sent += messages


class NotifierTests(unittest.TestCase):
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
        self.app = Shown()
        self.notifier = n.Notifier(self.store, 31229, app=self.app)

    def put(self, flow, **changes):
        flow = dict(w.detail(self.store, flow['id']), **changes)
        with self.store.connect() as db:
            db.execute('UPDATE workspace_flows SET status=?,document=?,updated_at=? WHERE id=?', (flow['status'], json.dumps(flow), now(), flow['id']))

    def on(self):
        self.notifier.configure({'enabled': True})
        self.app.sent.clear()

    def titles(self):
        return [message['title'] for message in self.notifier.poll()]

    def test_off_until_turned_on_and_old_items_are_not_news(self):
        task, flow, _ = self.flow()
        self.put(flow, status='awaiting_plan')
        self.assertEqual((self.notifier.poll(), self.app.built), ([], 0))
        with self.assertRaises(ValueError):
            self.notifier.configure({'test': True})
        self.assertTrue(self.notifier.configure({'enabled': True})['enabled'])
        self.assertEqual([m['title'] for m in self.app.sent], ['알림이 켜졌습니다'])
        self.assertEqual(self.titles(), [])
        self.notifier.configure({'enabled': False})
        self.put(flow, status='awaiting_approval')
        self.assertEqual(self.titles(), [])
        for bad in ({}, {'enabled': 1}, {'enabled': True, 'x': 1}, {'test': False}):
            with self.assertRaises(ValueError):
                self.notifier.configure(bad)

    def test_each_stop_is_announced_once_with_its_own_text(self):
        task, flow, _ = self.flow()
        self.on()
        self.put(flow, status='awaiting_plan', stage='plan', plan_revision=1)
        message = self.notifier.poll()[0]
        self.assertEqual((message['title'], message['page']), ('계획을 확인해 주세요', 'task/' + task['id']))
        self.assertIn(task['title'], message['subtitle'])
        self.put(flow, status='awaiting_plan', stage='plan', plan_revision=2)
        self.assertEqual(self.titles(), [], 'saving an edited plan is the user, not news')
        self.assertEqual(n.Notifier(self.store, 31229, app=self.app).poll(), [], 'a restart does not repeat it')
        self.put(flow, status='running', stage='code')
        self.assertEqual(self.titles(), [])
        pending = dict(id='x', stage='test', result=dict(unverified=[1, 2]))
        self.put(flow, status='paused', stage='test', error='…', unverified_pending=pending)
        message = self.notifier.poll()[0]
        self.assertEqual(message['title'], '직접 확인할 항목이 있습니다')
        self.assertIn('2개', message['body'])
        self.put(flow, status='running', unverified_pending=None)
        self.titles()
        self.put(flow, status='paused', stage='plan', questions_pending=True)
        self.assertEqual(self.titles(), ['AI가 질문했습니다'])
        self.put(flow, status='paused', questions_pending=False, stage='code', error=n.STOPPED)
        self.assertEqual(self.titles(), [], 'the user stopped it')
        self.put(flow, status='awaiting_approval', stage='review', error=None)
        self.assertTrue(self.notifier.poll()[0]['page'].endswith('/review'))
        self.put(flow, status='applied')
        self.assertEqual(self.titles(), [])

    def test_a_real_flow_announces_the_plan_and_the_change(self):
        task, flow, _ = self.flow()
        self.on()
        seen, real = [], self.engine._save
        with patch.object(self.engine, '_save', side_effect=lambda *a, **k: (real(*a, **k), seen.extend(self.titles()))[0]):
            self.assertEqual(self.complete_flow(flow)['status'], 'awaiting_approval')
        self.assertEqual(seen, ['계획을 확인해 주세요', '변경을 확인해 주세요'])

    def test_stop_word_matches_the_engine(self):
        task, flow, _ = self.flow()
        self.assertEqual(self.engine.pause(flow['id'])['error'], n.STOPPED)

    def test_direct_runs_count_when_long_or_failed(self):
        task = self.task()
        self.on()

        def run(status, seconds, ago=0, tool='codex', flow_id=None):
            end = datetime.now(timezone.utc) - timedelta(minutes=ago)
            with self.store.connect() as db:
                db.execute('INSERT INTO workspace_runs(id,task_id,flow_id,tool,status,created_at,finished_at,' + self.filler[0] + ') VALUES (?,?,?,?,?,?,?,' + self.filler[1] + ')',
                           (uuid.uuid4().hex, task['id'], flow_id, tool, status, (end - timedelta(seconds=seconds)).isoformat(), end.isoformat()))
        with self.store.connect() as db:
            needed = [r['name'] for r in db.execute('PRAGMA table_info(workspace_runs)') if r['notnull'] and r['dflt_value'] is None
                      and r['name'] not in ('id', 'task_id', 'flow_id', 'tool', 'status', 'created_at', 'finished_at')]
        self.filler = ','.join(needed), ','.join("'x-%s'" % name for name in needed)
        run('succeeded', 125)
        message = self.notifier.poll()[0]
        self.assertEqual((message['title'], message['body'], message['page']), ('AI 응답이 도착했습니다', '2분 5초 걸렸습니다.', 'task/' + task['id'] + '/chat'))
        for args in (('succeeded', 10), ('stopped', 300), ('succeeded', 300, 45)):
            run(*args)
            self.assertEqual(self.titles(), [], args)
        run('succeeded', 300, tool='validator')
        self.assertEqual(self.titles(), [])
        run('failed', 3)
        self.assertEqual(self.titles(), ['직접 지시가 끝나지 못했습니다'])
        # Integration reviews have no flow_id. Their parent graph owns the alert.
        with self.store.connect() as db:
            db.execute("UPDATE boards SET origin='internal' WHERE id=?", (task['board_id'],))
        run('failed', 3)
        run('succeeded', 125)
        self.assertEqual(self.titles(), [])

    def test_many_at_once_become_one_and_a_failure_is_reported_once(self):
        created = [self.flow()[1] for _ in range(5)]
        self.on()
        for flow in created:
            self.put(flow, status='awaiting_plan')
        self.assertEqual(self.titles(), ['확인할 일이 5개 있습니다'])
        for flow in created:
            self.put(flow, status='running')
        self.notifier.poll()
        self.put(created[0], status='awaiting_approval')
        self.app.fail = True
        with self.assertRaises(ValueError):
            self.notifier.poll()
        self.app.fail = False
        self.assertEqual(self.titles(), [], 'not retried forever')

    def test_graphs_and_their_children(self):
        task, flow, _ = self.flow()
        parent = self.task()
        self.on()

        def graph(**changes):
            document = dict(dict(id='g', status='running', nodes=[dict(task_id=task['id'])], replans=0), **changes)
            with self.store.connect() as db:
                db.execute('DELETE FROM task_graphs')
                columns = [r['name'] for r in db.execute('PRAGMA table_info(task_graphs)')]
                values = dict(id='g', task_id=parent['id'], status=document['status'], document=json.dumps(document), created_at=now(), updated_at=now())
                db.execute('INSERT INTO task_graphs(%s) VALUES (%s)' % (','.join(columns), ','.join('?' * len(columns))), [values.get(name, '') for name in columns])
        graph()
        self.put(flow, status='awaiting_approval')
        self.assertEqual(self.titles(), [], 'the parent integrates a finished child')
        graph(status='paused')
        self.assertEqual(self.titles(), [], 'the user paused it')
        graph(status='awaiting_apply')
        message = self.notifier.poll()[0]
        self.assertEqual((message['title'], message['page']), ('통합 변경을 확인해 주세요', 'task/' + parent['id'] + '/graph'))


class AppTests(unittest.TestCase):
    def setUp(self):
        import tempfile
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.app = n.App(Path(temporary.name) / 'it\'s "here"')

    def test_the_app_is_built_signed_and_quiet(self):
        with patch.object(n, 'IDENTIFIER', 'com.kanban.workspace.notifier.test'):
            self.app.build()
            info = plistlib.loads((self.app.path / 'Contents' / 'Info.plist').read_bytes())
            self.assertEqual((info['CFBundleIdentifier'], info['LSUIElement']), (n.IDENTIFIER, True))
            self.assertFalse([key for key in info if key.endswith('UsageDescription')], 'it asks for no access')
            self.assertEqual(subprocess.run(['codesign', '-v', str(self.app.path)], capture_output=True).returncode, 0)
            with patch.object(self.app, 'run', side_effect=AssertionError('built twice')):
                self.app.build()

    def test_messages_are_files_and_the_page_follows_what_is_unopened(self):
        with patch.object(self.app, 'build'), patch.object(self.app, 'run') as run:
            (self.app.folder / 'queue').mkdir(parents=True)
            one = dict(title='제목', subtitle='" & (do shell script "x")', body='본문', page='task/a')
            self.app.send([one], 'http://127.0.0.1:1')
            files = list((self.app.folder / 'queue').glob('*.txt'))
            self.assertEqual(files[0].read_text(), '제목\n" & (do shell script "x")\n본문\n')
            self.assertEqual(run.call_args.args, ('/usr/bin/open', '-g', str(self.app.path)))
            self.assertEqual((self.app.folder / 'open.txt').read_text(), 'http://127.0.0.1:1/#task/a\n')
            self.app.send([one], 'http://127.0.0.1:1')
            self.assertEqual((self.app.folder / 'open.txt').read_text(), 'http://127.0.0.1:1/#home\n', 'two unopened ones: the list shows both')


if __name__ == '__main__':
    unittest.main()

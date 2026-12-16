import copy
import json
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from kanban import collaboration as c
from kanban.server import handler
from kanban.store import Store
from kanban.update_db import backup


class CollaborationTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.store = Store(self.root / 'test.sqlite3')
        self.board = self.store.create_board('project', str(self.root))

    def payload(self):
        return dict(id=uuid.uuid4().hex, board_id=self.board['id'], title='로그인 화면',
                    goal='화면을 만든다.\n오류를 표시한다.', roles=copy.deepcopy(c.DEFAULT_ROLES))

    def test_defaults_snapshot_survive_reopen_and_backup(self):
        a = c.create(self.store, self.payload())
        assigned = copy.deepcopy(c.DEFAULT_ROLES)
        assigned['plan'] = dict(tool='ollama', model='my-local-model', effort='medium')
        c.save_defaults(self.store, dict(roles=assigned, revision=0))
        data = self.payload()
        data['roles'] = c.defaults(self.store)['roles']
        b = c.create(self.store, data)
        reopened = Store(self.store.path)
        self.assertEqual(c.detail(reopened, a['id'])['roles'], c.DEFAULT_ROLES)
        self.assertEqual(c.detail(reopened, b['id'])['roles'], assigned)
        self.assertEqual(c.defaults(reopened)['roles'], assigned)
        target = self.root / 'backup.sqlite3'
        backup(self.store.path, target)
        self.assertEqual(c.detail(Store(target), b['id'])['goal'], data['goal'])
        self.assertEqual(len(self.store.cards()), 0)

    def test_effort_roundtrip_and_legacy_default(self):
        data = self.payload()
        for assignment in data['roles'].values():
            assignment.pop('effort')
        task = c.create(self.store, data)
        self.assertTrue(all(a['effort'] == 'medium' for a in task['roles'].values()))
        # Pre-effort payloads remain retry-compatible after normalizing their stored JSON.
        with self.store.connect() as db:
            db.execute('UPDATE collaboration_tasks SET roles=?,creation_payload=? WHERE id=?',
                       (json.dumps(data['roles']), json.dumps({k: v for k, v in data.items() if k != 'id'}, sort_keys=True), task['id']))
        self.assertEqual(c.create(self.store, data)['id'], task['id'])
        assigned = c.defaults(self.store)['roles']
        assigned['plan']['effort'] = 'high'
        c.save_defaults(self.store, dict(roles=assigned, revision=0))
        self.assertEqual(c.defaults(Store(self.store.path))['roles']['plan']['effort'], 'high')
        self.assertEqual(c.detail(self.store, task['id'])['roles']['plan']['effort'], 'medium')
        for bad in ('infinite', None, [], True):
            invalid = self.payload()
            invalid['roles']['code']['effort'] = bad
            with self.assertRaises(ValueError):
                c.create(self.store, invalid)

    def test_retries_and_duplicate_creation_are_idempotent(self):
        payload = self.payload()
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(lambda _: c.create(self.store, payload), range(5)))
        self.assertTrue(all(row['id'] == payload['id'] for row in results))
        self.assertEqual(c.listing(self.store)['total'], 1)
        self.assertEqual(len(c.detail(self.store, payload['id'])['events']), 1)
        with self.assertRaises(c.Conflict):
            c.create(self.store, dict(payload, goal='different'))

    def test_concurrent_settings_do_not_silently_overwrite(self):
        def save(i):
            roles = copy.deepcopy(c.DEFAULT_ROLES)
            roles['code']['model'] = str(i)
            try:
                c.save_defaults(self.store, dict(roles=roles, revision=0))
                return True
            except c.Conflict:
                return False
        with ThreadPoolExecutor(max_workers=5) as pool:
            results = list(pool.map(save, range(5)))
        self.assertEqual(sum(results), 1)
        self.assertEqual(c.defaults(self.store)['revision'], 1)

    def test_edit_conflict_archive_restore_and_no_execute_transition(self):
        task = c.create(self.store, self.payload())
        edit = dict(revision=1, title='바뀐 제목', goal='수정 목표', roles=task['roles'])
        edited = c.update(self.store, task['id'], edit)
        self.assertEqual(edited['revision'], 2)
        with self.assertRaises(c.Conflict):
            c.update(self.store, task['id'], edit)
        c.update(self.store, task['id'], dict(revision=2, archived=True))
        self.assertEqual(c.listing(self.store)['total'], 0)
        self.assertEqual(c.listing(self.store, archived=True)['total'], 1)
        with self.assertRaises(ValueError):
            c.update(self.store, task['id'], dict(edit, revision=3))
        restored = c.update(self.store, task['id'], dict(revision=3, archived=False))
        self.assertEqual(restored['goal'], '수정 목표')
        self.assertEqual(restored['status'], 'draft')
        with self.assertRaises(ValueError):
            c.update(self.store, task['id'], dict(revision=4, status='running'))
        self.assertEqual([e['kind'] for e in restored['events']], ['restored', 'archived', 'edited', 'created'])

    def test_existing_card_and_settings_are_unchanged_by_migration(self):
        card = self.store.create_card(self.board['id'], 'existing', 'keep', 'codex')
        self.store.set_setting('collection_enabled', 'false')
        with self.store.connect() as db:
            # Simulate the immediately preceding schema, then perform additive migration.
            for table in ('collaboration_events', 'collaboration_tasks', 'collaboration_defaults'):
                db.execute('DROP TABLE ' + table)
        reopened = Store(self.store.path)
        self.assertEqual(reopened.card(card['id'])['prompt'], 'keep')
        self.assertEqual(reopened.setting('collection_enabled'), 'false')
        self.assertEqual(c.listing(reopened)['tasks'], [])

    def test_bad_input_remote_projects_and_pagination(self):
        for field, value in [('id', '../x'), ('goal', ''), ('title', 'x'*121), ('board_id', []),
                             ('roles', {}), ('roles', {'plan': 'codex'})]:
            with self.subTest(field=field, value=value), self.assertRaises(ValueError):
                c.create(self.store, dict(self.payload(), **{field: value}))
        for model in ([], 'a\nb', 'x'*161):
            payload = self.payload()
            payload['roles']['plan']['model'] = model
            with self.assertRaises(ValueError):
                c.create(self.store, payload)
        with self.store.connect() as db:
            db.execute('UPDATE boards SET device_id=? WHERE id=?', ('remote', self.board['id']))
        with self.assertRaises(ValueError):
            c.create(self.store, self.payload())
        with self.store.connect() as db:
            db.execute("UPDATE boards SET device_id='' WHERE id=?", (self.board['id'],))
        for _ in range(51):
            c.create(self.store, self.payload())
        first = c.listing(self.store)
        second = c.listing(self.store, offset=first['next_offset'])
        self.assertEqual((len(first['tasks']), len(second['tasks']), second['next_offset']), (50, 1, None))
        self.assertEqual(len({t['id'] for t in first['tasks']+second['tasks']}), 51)

    def test_http_contract_and_local_boundary(self):
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler(self.store))
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def request(method, path, data=None, headers=None):
            conn = HTTPConnection('127.0.0.1', server.server_address[1])
            conn.request(method, path, json.dumps(data) if data is not None else None,
                         dict({'Content-Type': 'application/json'}, **(headers or {})))
            r = conn.getresponse()
            status, raw, csp = r.status, r.read(), r.getheader('Content-Security-Policy')
            conn.close()
            return status, raw, csp
        for path in ('/', '/kanban', '/workspace.js', '/workspace.css'):
            status, _, csp = request('GET', path)
            self.assertEqual(status, 200)
            self.assertIn("default-src 'self'", csp)
        self.assertIn(b'/workspace.js', request('GET', '/')[1])
        self.assertIn(b'/app.js', request('GET', '/kanban')[1])
        data = self.payload()
        self.assertEqual(request('POST', '/api/collaboration/tasks', data)[0], 200)
        self.assertEqual(request('POST', '/api/collaboration/tasks', data)[0], 200)
        self.assertEqual(request('POST', '/api/collaboration/tasks', dict(data, title='changed'))[0], 409)
        for headers in ({'Origin':'https://evil.example'}, {'Host':'evil.example'}, {'Sec-Fetch-Site':'cross-site'}):
            self.assertEqual(request('GET', '/api/collaboration/tasks', headers=headers)[0], 403)
            self.assertEqual(request('POST', '/api/collaboration/defaults', dict(roles=c.DEFAULT_ROLES,revision=0), headers)[0], 403)
        self.assertEqual(request('POST', '/api/collaboration/tasks', data, {'Content-Type':'text/plain'})[0], 415)
        self.assertEqual(request('PATCH', '/api/collaboration/tasks/'+data['id'], dict(revision=0,archived=True))[0], 409)
        self.assertEqual(request('GET', '/api/collaboration/tasks?offset=bad')[0], 400)
        self.assertEqual(request('GET', '/api/collaboration/tasks/../oops')[0], 400)
        self.assertEqual(request('POST', '/api/collaboration/tasks/'+data['id']+'/start', {})[0], 404)


if __name__ == '__main__':
    unittest.main()

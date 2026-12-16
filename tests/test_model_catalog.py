import json
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch
from kanban import model_catalog as m
from kanban.store import Store


def catalog_entry(name='one'):
    return {'models': [m.model('', 'Default', ['medium']), m.model(name, name, ['low', 'medium'])], 'note': 'metadata'}


class ModelCatalogTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.store = Store(Path(self.tmp.name) / 'test.sqlite3')

    def test_claude_future_version_resolved_and_no_invented_efforts(self):
        with patch.object(m, 'claude_metadata', return_value=[
            {'value': 'default', 'resolvedModel': 'claude-opus-9-2', 'supportedEffortLevels': ['medium', 'high']},
            {'value': 'opus', 'resolvedModel': 'claude-opus-9-2', 'displayName': 'Opus', 'supportedEffortLevels': ['medium', 'high']},
            {'value': 'claude-newfamily-7-3', 'displayName': 'New Family'},
        ]):
            models = m.claude_models()['models']
        self.assertEqual([x['value'] for x in models], ['', 'claude-opus-9-2', 'claude-newfamily-7-3'])
        self.assertEqual(models[1]['label'], 'Opus 9.2')
        self.assertEqual(models[0]['label'], 'Opus 9.2 (기본)')
        self.assertEqual(models[1]['efforts'], ['medium', 'high'])
        self.assertEqual(models[2]['efforts'], ['default'])

    def test_codex_hidden_and_invalid_effort(self):
        with patch.object(m, 'codex_metadata', return_value=[
            {'model': 'future', 'displayName': 'Future', 'isDefault': True,
             'supportedReasoningEfforts': [{'reasoningEffort': 'medium'}, {'reasoningEffort': 'invalid'}]},
            {'model': 'hidden', 'hidden': True},
        ]):
            models = m.codex_models()['models']
        self.assertEqual([x['value'] for x in models], ['', 'future'])
        self.assertEqual(models[1]['efforts'], ['medium'])
        self.assertEqual(models[0]['label'], 'Future (기본)')

    def test_default_after_duplicate_and_missing_default(self):
        for fetch, build, rows in [
            ('claude_metadata', m.claude_models, [
                {'value': 'opus', 'resolvedModel': 'claude-opus-9-2'},
                {'value': 'default', 'resolvedModel': 'claude-opus-9-2'}]),
            ('codex_metadata', m.codex_models, [
                {'model': 'future', 'displayName': 'Future'},
                {'model': 'future', 'isDefault': True}]),
        ]:
            with self.subTest(fetch=fetch):
                with patch.object(m, fetch, return_value=rows):
                    models = build()['models']
                self.assertEqual(len(models), 2)
                self.assertEqual(models[0]['label'], models[1]['label'] + ' (기본)')
                with patch.object(m, fetch, return_value=rows[:1]):
                    self.assertEqual(build()['models'][0]['label'], m.UNKNOWN_DEFAULT)

    def test_legacy_default_cache_refreshes_without_losing_explicit_models(self):
        saved = {t: {**m.empty_tool(t), **catalog_entry(), 'last_attempt_at': m.stamp()}
                 for t in m.NOTES}
        saved['claude']['models'][0]['label'] = '도구 기본 모델'
        self.store.set_setting(m.CACHE_KEY, json.dumps(saved))
        calls = []
        def fetch():
            calls.append(1)
            return catalog_entry('new')
        manager = m.Catalog(self.store, {t: fetch for t in m.NOTES})
        self.addCleanup(manager.stop)
        models = manager.snapshot()['tools']['claude']['models']
        self.assertEqual(models[0]['label'], m.UNKNOWN_DEFAULT)
        self.assertEqual(models[1]['value'], 'one')
        manager.get()
        manager.worker.join(2)
        self.assertEqual(calls, [1])
        self.assertEqual(manager.snapshot()['tools']['claude']['models'][1]['value'], 'new')

    def test_ollama_capabilities(self):
        def request(method, path, body=None):
            if path == '/api/tags':
                return {'models': [{'name': name} for name in ('a', 'b', 'c', 'd')]}
            return {'a': {'thinking': {'values': ['low', 'medium', 'high']}},
                    'b': {'thinking': {'values': [True, False]}},
                    'c': {'thinking': {'values': [False]}}, 'd': {}}[body['model']]
        with patch.object(m, 'ollama_request', side_effect=request):
            models = m.ollama_models()['models']
        self.assertEqual([x['efforts'] for x in models[1:]],
                         [['low', 'medium', 'high'], ['on', 'off'], ['default'], ['default']])

    def test_cache_daily_failure_retention_restart_and_no_selection_changes(self):
        calls = []
        def fetch():
            calls.append(1)
            return catalog_entry()
        manager = m.Catalog(self.store, {t: fetch for t in m.NOTES})
        self.addCleanup(manager.stop)
        self.store.set_setting('unrelated', 'keep')
        manager.get()
        manager.worker.join(2)
        first = manager.snapshot()
        self.assertEqual(len(calls), 3)
        self.assertTrue(all(x['last_checked_at'] for x in first['tools'].values()))
        manager.get()
        self.assertEqual(len(calls), 3)
        first['tools']['claude']['models'].clear()
        self.assertEqual(len(manager.snapshot()['tools']['claude']['models']), 2)
        restored = m.Catalog(self.store, {t: fetch for t in m.NOTES})
        self.assertEqual(restored.get()['tools'], manager.snapshot()['tools'])
        self.assertIsNone(restored.worker)
        before = restored.snapshot()['tools']['claude']['last_checked_at']
        def fail():
            raise OSError('secret provider response')
        restored.fetchers = {t: fail for t in m.NOTES}
        restored.refresh(force=True)
        restored.worker.join(2)
        result = restored.snapshot()
        self.assertEqual(result['tools']['claude']['last_checked_at'], before)
        self.assertEqual(result['tools']['claude']['models'][1]['value'], 'one')
        self.assertNotIn('secret', json.dumps(result))
        self.assertTrue(result['tools']['claude']['error'])
        self.assertEqual(self.store.setting('unrelated'), 'keep')
        self.assertEqual(m.Catalog(self.store).snapshot()['tools'], result['tools'])
        restored.stop()

    def test_nonblocking_single_flight_and_due_after_one_day(self):
        gate = threading.Event()
        calls = []
        def fetch():
            calls.append(1)
            gate.wait(2)
            return catalog_entry('new')
        manager = m.Catalog(self.store, {t: fetch for t in m.NOTES})
        self.addCleanup(manager.stop)
        try:
            self.assertTrue(manager.get()['refreshing'])
            worker = manager.worker
            for _ in range(4):
                manager.refresh(force=True)
            self.assertIs(manager.worker, worker)
        finally:
            gate.set()
        manager.worker.join(2)
        self.assertEqual(len(calls), 3)
        with patch.object(m, 'age', return_value=m.DAY + 1):
            manager.get()
            manager.worker.join(2)
        self.assertEqual(len(calls), 6)

    def test_refresh_http_guard_and_payload(self):
        from http.server import ThreadingHTTPServer
        from http.client import HTTPConnection
        from kanban.server import handler
        manager = m.Catalog(self.store, {t: catalog_entry for t in m.NOTES})
        self.addCleanup(manager.stop)
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler(self.store, models=manager))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        port = server.server_address[1]
        def request(body, extra=None):
            conn = HTTPConnection('127.0.0.1', port)
            conn.request('POST', '/api/collaboration/models/refresh', json.dumps(body),
                         {'Content-Type': 'application/json', **(extra or {})})
            response = conn.getresponse()
            value = response.status, json.loads(response.read())
            conn.close()
            return value
        self.assertEqual(request({}, {'Origin': 'https://example.com'})[0], 403)
        self.assertEqual(request({'prompt': 'hello'})[0], 400)
        self.assertIsNone(manager.worker)
        self.assertEqual(request({})[0], 200)
        manager.worker.join(2)
        self.assertTrue(manager.snapshot()['tools']['claude']['last_checked_at'])

    def test_corrupt_cache_and_failed_storage(self):
        self.store.set_setting(m.CACHE_KEY, '{bad')
        manager = m.Catalog(self.store, {t: catalog_entry for t in m.NOTES})
        self.addCleanup(manager.stop)
        with patch.object(self.store, 'set_setting', side_effect=OSError('disk full')):
            manager.refresh()
            manager.worker.join(2)
        result = manager.snapshot()
        self.assertFalse(result['refreshing'])
        self.assertIn('저장하지 못', result['storage_error'])
        self.assertEqual(result['tools']['codex']['models'][1]['value'], 'one')


if __name__ == '__main__':
    unittest.main()

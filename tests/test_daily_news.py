import json
import tempfile
import threading
import unittest
from http.client import HTTPConnection
from http.server import ThreadingHTTPServer
from pathlib import Path

from kanban import daily_news
from kanban.server import handler
from kanban.store import Store


class DailyNewsTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.store = Store(Path(self.temp.name) / 'test.sqlite3')
        self.folder = daily_news.folder(self.store)

    def write(self, name, value):
        self.folder.mkdir(exist_ok=True)
        (self.folder / name).write_text(value if isinstance(value, str) else json.dumps(value, ensure_ascii=False), encoding='utf-8')

    def day(self, date, **sections):
        return {'date': date, 'generated_at': date + 'T08:31:00+09:00',
                'summary': [{'emoji': '🤖', 'title': '새 API 공개', 'keywords': 'API'}], 'sections': sections}

    def test_empty_folder(self):
        index = daily_news.index(self.store)
        self.assertEqual(index['days'], [])
        self.assertEqual(index['folder'], str(self.folder))

    def test_index_lists_newest_first_and_counts_roles(self):
        item = {'emoji': '🤖', 'title': '새 API 공개', 'summary': '요약', 'source': 'https://example.com/a'}
        self.write('2026-12-22.json', self.day('2026-12-22', dev=[item], design=[]))
        self.write('2026-12-23.json', self.day('2026-12-23', dev=[item, item], design=[item], marketing=[]))
        days = daily_news.index(self.store)['days']
        self.assertEqual([d['date'] for d in days], ['2026-12-23', '2026-12-22'])
        self.assertEqual(days[0]['counts'], {'dev': 2, 'design': 1, 'marketing': 0})
        # A role the day did not cover has no count, unlike a role with no news.
        self.assertNotIn('marketing', days[1]['counts'])

    def test_bad_files_are_reported_not_listed(self):
        self.write('2026-12-20.json', '{broken')
        self.write('2026-12-21.json', self.day('2026-12-19', dev=[]))
        self.write('notes.json', '{}')
        index = daily_news.index(self.store)
        self.assertEqual(index['days'], [])
        self.assertEqual(sorted(x['file'] for x in index['invalid']), ['2026-12-20.json', '2026-12-21.json'])

    def test_items_are_cleaned(self):
        self.write('2026-12-23.json', self.day('2026-12-23', dev=[
            {'title': '안전한 링크', 'summary': '요약', 'source': 'javascript:alert(1)'},
            {'title': '', 'summary': '제목 없음'}, 'text', {'title': '정상', 'source': 'https://example.com'}]))
        dev = daily_news.day(self.store, '2026-12-23')['sections']['dev']
        self.assertEqual([x['title'] for x in dev], ['안전한 링크', '정상'])
        self.assertEqual(dev[0]['source'], '')
        self.assertEqual(dev[1]['source'], 'https://example.com')

    def test_http(self):
        self.write('2026-12-23.json', self.day('2026-12-23', dev=[]))
        server = ThreadingHTTPServer(('127.0.0.1', 0), handler(self.store))
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)
        def get(path):
            connection = HTTPConnection('127.0.0.1', server.server_address[1])
            connection.request('GET', path)
            response = connection.getresponse()
            result = response.status, json.loads(response.read())
            connection.close()
            return result
        status, index = get('/api/daily-news')
        self.assertEqual((status, index['days'][0]['date']), (200, '2026-12-23'))
        status, day = get('/api/daily-news?date=2026-12-23')
        self.assertEqual((status, day['sections']), (200, {'dev': []}))
        self.assertEqual(get('/api/daily-news?date=2026-12-24')[0], 404)
        self.assertEqual(get('/api/daily-news?date=../../x')[0], 400)
        connection = HTTPConnection('127.0.0.1', server.server_address[1])
        connection.request('GET', '/workspace-news.js')
        self.assertEqual(connection.getresponse().status, 200)
        connection.close()


if __name__ == '__main__':
    unittest.main()

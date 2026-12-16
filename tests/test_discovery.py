from datetime import datetime
import json
from pathlib import Path
import tempfile
import time
import unittest
from unittest.mock import patch
from kanban.store import Store
from kanban import discovery as d
from kanban.collaboration import Conflict

class DiscoveryTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.store=Store(Path(self.temp.name)/'db.sqlite3')
        self.data=dict(kind='github',target='example/tool',frequency='daily',timezone='Asia/Seoul',hour=9,keywords=['accessibility'],enabled=True)
    def response(self,source):return {'status':200,'data':[{'tag_name':'v1','body':'accessibility check','html_url':'https://example.invalid/release'}],'etag':'abc','url':'https://api.github.com/test'}
    def test_duplicate_release_and_reason(self):
        source=d.create(self.store,self.data)
        d.run(self.store,source['id'],True,self.response);d.run(self.store,source['id'],True,self.response)
        items=d.listing(self.store)['candidates'];self.assertEqual(len(items),1);self.assertIn('accessibility',items[0]['reason']);self.assertFalse(items[0]['verified'])
    def test_offline_catchup_once(self):
        source=d.create(self.store,self.data)
        with self.store.connect() as db:db.execute('UPDATE discovery_sources SET next_run=? WHERE id=?',(time.time()-7*86400,source['id']))
        calls=[]
        def fetch(value):calls.append(value);return self.response(value)
        d.run(self.store,source['id'],False,fetch);d.run(self.store,source['id'],False,fetch);self.assertEqual(len(calls),1)
    def test_active_lease_blocks_duplicate(self):
        source=d.create(self.store,self.data)
        def fetch(value):
            with self.assertRaises(Conflict):d.run(self.store,source['id'],True,self.response)
            return self.response(value)
        d.run(self.store,source['id'],True,fetch)
    def test_pause_revokes_pending_result(self):
        source=d.create(self.store,self.data)
        def fetch(value):d.enable(self.store,source['id'],False);return self.response(value)
        d.run(self.store,source['id'],True,fetch)
        self.assertFalse(d.get(self.store,source['id'])['enabled']);self.assertEqual(d.listing(self.store)['candidates'],[])
    def test_rate_limit_and_failed_retry(self):
        source=d.create(self.store,self.data)
        result=d.run(self.store,source['id'],True,lambda _:dict(status=429,retry=600))
        self.assertEqual(result['status'],'rate_limited');self.assertGreater(result['next_run'],time.time()+590)
        def offline(_):raise OSError('offline')
        self.assertEqual(d.run(self.store,source['id'],True,offline)['status'],'retry_wait')
    def test_not_modified_keeps_candidates(self):
        source=d.create(self.store,self.data);d.run(self.store,source['id'],True,self.response)
        d.run(self.store,source['id'],True,lambda _:dict(status=304,etag='abc',url='same'))
        self.assertEqual(len(d.listing(self.store)['candidates']),1)
    def test_timezone_and_no_arbitrary_url(self):
        source=d.create(self.store,self.data);self.assertEqual(datetime.fromtimestamp(source['next_run'],d.ZoneInfo('Asia/Seoul')).hour,9)
        with self.assertRaises(ValueError):d.create(self.store,dict(self.data,target='http://localhost:8000'))
    def test_registry_cursor(self):
        source=d.create(self.store,dict(self.data,kind='mcp',target='filesystem'))
        payload={'servers':[{'server':{'name':'io.example/tool','version':'1','description':'file system'}}],'metadata':{'nextCursor':'next'}}
        result=d.run(self.store,source['id'],True,lambda _:dict(status=200,data=payload,url='registry'))
        self.assertEqual(result['cursor'],'next')
        self.assertEqual(d.run(self.store,source['id'],True,lambda _:dict(status=200,data=payload,url='registry'))['status'],'retry_wait')
    def test_github_pagination_preserves_candidates_until_last_page(self):
        source=d.create(self.store,self.data)
        first=dict(self.response(source),next_cursor='2')
        result=d.run(self.store,source['id'],True,lambda _:first)
        self.assertEqual(result['cursor'],'2')
        second=dict(status=200,data=[dict(tag_name='v2',body='another release')],url='page2',next_cursor=None)
        result=d.run(self.store,source['id'],True,lambda _:second)
        self.assertIsNone(result['cursor']);self.assertEqual(len(d.listing(self.store)['candidates']),2)

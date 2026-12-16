import io
from pathlib import Path
import tempfile
import unittest
import zipfile
from kanban import discovery, candidate_artifacts as a, tool_registry
from kanban.store import Store


class ArtifactTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup);self.store=Store(Path(self.temp.name)/'db.sqlite3')
        source=discovery.create(self.store,dict(kind='github',target='example/skill',frequency='daily',timezone='UTC',hour=1,keywords=[],enabled=False))
        discovery.run(self.store,source['id'],manual=True,fetcher=lambda _:dict(status=200,data=[dict(tag_name='v1')],url='fixture'))
        self.data=dict(source_id=source['id'],name='example/skill',version='v1')
    def archive(self,files):
        stream=io.BytesIO()
        with zipfile.ZipFile(stream,'w') as archive:
            for name,body in files.items():archive.writestr(name,body)
        return stream.getvalue()
    def test_staging_is_review_only_content_addressed_and_tamper_checked(self):
        raw=self.archive({'skill-v1/SKILL.md':'Review tests.','skill-v1/LICENSE':'MIT'})
        seen=[]
        def fetch(url):seen.append(url);return raw
        result=a.stage(self.store,self.data,fetch)
        self.assertFalse(result['installed']);self.assertFalse(result['verified']);self.assertEqual(result['license_files'],['LICENSE'])
        self.assertEqual(tool_registry.listing(self.store),[])
        self.assertEqual(seen,['https://codeload.github.com/example/skill/zip/refs/tags/v1'])
        self.assertEqual(a.stage(self.store,self.data,fetch)['directory'],result['directory'])
        (Path(result['directory'])/'SKILL.md').write_text('tampered')
        with self.assertRaises(ValueError):a.stage(self.store,self.data,fetch)
    def test_traversal_duplicate_and_secret_rejected(self):
        for files in [{'root/../../outside':'bad'},{'root/.env':'secret'},{'one/a':'a','two/b':'b'}]:
            with self.assertRaises(ValueError):a.stage(self.store,self.data,lambda _:self.archive(files))
        self.assertFalse((Path(self.temp.name)/'outside').exists())

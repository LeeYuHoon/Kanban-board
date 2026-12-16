import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from kanban.store import Store
from kanban import tool_registry as r, capabilities as c
from kanban.collaboration import Conflict

class ToolTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory();self.addCleanup(self.temp.cleanup)
        self.root=Path(self.temp.name);self.source=self.root/'source';self.source.mkdir()
        (self.source/'SKILL.md').write_text('Review accessibility and report findings.')
        self.store=Store(self.root/'state/db.sqlite3')
        self.metadata=dict(name='accessibility',version='1.0',kind='skill',source='local reviewed fixture',license='MIT',hosts=['claude','codex'],capabilities=['a11y'],permissions=['project.read'],dependencies=[],entrypoint=[])
        version_patch=patch.object(c,'host_version',return_value='0.167.0');version_patch.start();self.addCleanup(version_patch.stop)
        self.combo=dict(host='codex',host_version='0.167.0',model='qa',device='main',auth='configured',permissions=['project.read'])
    def register(self):return r.register(self.store,dict(directory=str(self.source),metadata=self.metadata))
    def test_pinned_install_and_disable(self):
        tool=self.register();r.install(self.store,tool['id'],True)
        (self.source/'SKILL.md').write_text('upstream changed')
        self.assertEqual((r.verify(self.store,tool)/'SKILL.md').read_text(),'Review accessibility and report findings.')
        self.assertTrue(r.listing(self.store)[0]['enabled'])
        r.install(self.store,tool['id'],False);self.assertFalse(r.listing(self.store)[0]['enabled'])
        self.assertTrue(r.verify(self.store,tool).exists())
    def test_same_version_cannot_mutate(self):
        first=self.register();self.assertEqual(self.register()['id'],first['id'])
        (self.source/'SKILL.md').write_text('changed')
        with self.assertRaises(Conflict):self.register()
    def test_secrets_and_links_rejected(self):
        (self.source/'.env').write_text('secret')
        with self.assertRaises(ValueError):self.register()
        (self.source/'.env').unlink();(self.source/'link.md').symlink_to(self.source/'SKILL.md')
        with self.assertRaises(ValueError):self.register()
    def test_tampered_install_fails(self):
        tool=self.register();(r.verify(self.store,tool)/'SKILL.md').write_text('changed')
        with self.assertRaises(ValueError):r.install(self.store,tool['id'],True)
    def test_host_model_permission_and_expiry_are_separate(self):
        tool=self.register();identifier=tool['id']
        c.check_metadata(self.store,identifier,self.combo);c.probe(self.store,identifier,self.combo)
        result=c.status(self.store,identifier,self.combo)
        self.assertEqual(result['connection']['status'],'passed');self.assertEqual(result['task']['status'],'unverified')
        self.assertEqual(c.status(self.store,identifier,dict(self.combo,model='different'))['metadata']['status'],'unverified')
        self.assertEqual(c.check_metadata(self.store,identifier,dict(self.combo,host='ollama'))['status'],'unsupported')
        self.assertEqual(c.check_metadata(self.store,identifier,dict(self.combo,permissions=[]))['status'],'unsupported')
        with patch('kanban.capabilities.time.time',return_value=10**12):self.assertEqual(c.status(self.store,identifier,self.combo)['metadata']['status'],'expired')
    def test_plugin_support_not_inferred(self):
        self.metadata.update(kind='plugin',hosts=['claude']);tool=self.register()
        self.assertEqual(c.check_metadata(self.store,tool['id'],self.combo)['status'],'unsupported')
        with self.assertRaises(ValueError):r.install(self.store,tool['id'],True)
    def test_dependencies_are_pinned(self):
        self.metadata['dependencies']=['uninstalled-release-id'];tool=self.register()
        with self.assertRaises(ValueError):r.install(self.store,tool['id'],True)

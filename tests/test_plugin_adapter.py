import json
from pathlib import Path
import tempfile
import unittest
from kanban import plugin_adapter


class PluginAdapterTests(unittest.TestCase):
    def test_pinned_documentation_and_executable_rejection(self):
        with tempfile.TemporaryDirectory() as temp:
            root=Path(temp);(root/'.claude-plugin').mkdir();(root/'skills/proof').mkdir(parents=True)
            manifest=root/'.claude-plugin/plugin.json'
            manifest.write_text(json.dumps(dict(name='proof',version='1')))
            (root/'skills/proof/SKILL.md').write_text('Report the verified result.')
            document=dict(name='proof',version='1',hosts=['claude'],permissions=['project.read'],entrypoint=[],files=['.claude-plugin/plugin.json','skills/proof/SKILL.md'])
            self.assertIn('Report the verified result.',plugin_adapter.body(root,document))
            manifest.write_text(json.dumps(dict(name='proof',version='1',hooks='hooks.json')))
            with self.assertRaisesRegex(ValueError,'executable'):plugin_adapter.body(root,document)
            manifest.write_text(json.dumps(dict(name='proof',version='1')))
            document['files'].append('hooks/hooks.json')
            with self.assertRaisesRegex(ValueError,'Only documentation'):plugin_adapter.body(root,document)

    def test_permissions_cannot_expand(self):
        with self.assertRaisesRegex(ValueError,'permissions'):
            plugin_adapter.body(Path('/unused'),dict(hosts=['claude'],permissions=['network'],entrypoint=[]))

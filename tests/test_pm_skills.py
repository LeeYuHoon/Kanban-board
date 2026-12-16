"""scripts/register_pm_skills.py: pinned files only, both hosts, no task evidence invented."""
import copy
import hashlib
import importlib.util
import tempfile
import unittest
import uuid
from pathlib import Path
from unittest import mock

from kanban import capabilities, collaboration as c, task_routing, tool_registry
from kanban.store import Store

SPEC = importlib.util.spec_from_file_location('register_pm_skills', Path(__file__).resolve().parents[1] / 'scripts' / 'register_pm_skills.py')
script = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(script)
VERSIONS = {'claude': '9.9.9', 'codex': '8.8.8'}


class RegisterTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = Store(self.root / 'state' / 'test.sqlite3')
        self.source = self.root / 'source'
        sources = copy.deepcopy(script.SOURCES)
        for key, source in sources.items():
            (self.source / key).mkdir(parents=True)
            (self.source / key / 'LICENSE').write_text(key + ' license fixture\n')
            source['license_sha256'] = hashlib.sha256((key + ' license fixture\n').encode()).hexdigest()
            for name, (path, _, capability) in source['skills'].items():
                text = '# ' + name + '\nfixture instructions for ' + name + '\n'
                (self.source / key / (name + '.md')).write_text(text)
                source['skills'][name] = (path, hashlib.sha256(text.encode()).hexdigest(), capability)
        patcher = mock.patch.object(script, 'SOURCES', sources)
        patcher.start()
        self.addCleanup(patcher.stop)
        self.names = {key + '-' + name for key, source in sources.items() for name in source['skills']}
        # The connection probe compares against the installed CLI version.
        patcher = mock.patch.object(capabilities, 'host_version', lambda host: VERSIONS.get(host))
        patcher.start()
        self.addCleanup(patcher.stop)

    def register(self, versions=VERSIONS):
        return script.register(self.store, str(self.source), versions)

    def test_registers_every_skill_enabled_for_both_hosts_without_task_evidence(self):
        rows = self.register()
        self.assertEqual(len(rows), 18)
        self.assertEqual({(name, host) for name, host, _, _ in rows},
                         {(name, host) for name in self.names for host in ('claude', 'codex')})
        for _, _, _, stages in rows:
            self.assertEqual(stages, {'metadata': 'passed', 'connection': 'passed', 'task': 'unverified'})
        tools = tool_registry.listing(self.store)
        self.assertEqual({tool['name'] for tool in tools}, self.names)
        for tool in tools:
            source = script.SOURCES[tool['name'].split('-')[0]]
            self.assertEqual((tool['kind'], tool['hosts'], tool['permissions'], tool['license'], tool['enabled'], tool['entrypoint']),
                             ('skill', ['claude', 'codex'], ['project.read'], source['license'], True, []))
            self.assertEqual(set(tool['files']), {'SKILL.md', 'LICENSE', 'SOURCE.txt'})
            self.assertIn(source['commit'], tool['source'])

    def test_running_twice_adds_nothing(self):
        first = self.register()
        second = self.register()
        self.assertEqual([row[2] for row in first], [row[2] for row in second])
        self.assertEqual(len(tool_registry.listing(self.store)), 9)

    def test_changed_file_is_refused_before_anything_is_registered(self):
        (self.source / 'research' / 'lean-canvas.md').write_text('tampered\n')
        with self.assertRaises(SystemExit):
            self.register()
        self.assertEqual(tool_registry.listing(self.store), [])

    def test_changed_license_is_refused(self):
        (self.source / 'pm' / 'LICENSE').write_text('other terms\n')
        with self.assertRaises(SystemExit):
            self.register()
        self.assertEqual(tool_registry.listing(self.store), [])

    def test_missing_host_cli_is_reported_and_the_other_host_is_still_checked(self):
        rows = self.register({'claude': '9.9.9', 'codex': None})
        by_host = {host: result for _, host, _, result in rows}
        self.assertIsInstance(by_host['codex'], str)
        self.assertEqual(by_host['claude']['connection'], 'passed')

    def test_skill_text_reaches_the_plan_role_on_either_host_only_as_a_trial(self):
        self.register()
        project = self.root / 'project'
        project.mkdir()
        board = self.store.create_board('앱', str(project))
        for host in ('claude', 'codex'):
            roles = copy.deepcopy(c.DEFAULT_ROLES)
            roles['plan']['tool'] = host
            task = c.create(self.store, dict(id=uuid.uuid4().hex, board_id=board['id'], title='스펙', goal='스펙 작성', roles=roles))
            combo = dict(host=host, host_version=VERSIONS[host], model='default', device='main', auth='configured', permissions=['project.read'])
            request = dict(task_id=task['id'], required=[dict(role='plan', capability='pm.spec')], preference='balanced',
                           combinations=dict(plan=combo), allow_delegation=False, trial=False)
            strict = task_routing.preview(self.store, request)
            self.assertFalse(strict['ready'], host)
            self.assertEqual([item['reason'] for item in strict['excluded']], ['대표 과제 검증 필요'])
            trial = task_routing.preview(self.store, dict(request, trial=True))
            self.assertTrue(trial['ready'], host)
            self.assertIn('fixture instructions for write-spec', task_routing.prompt(trial, 'plan'))
            self.assertEqual(task_routing.prompt(trial, 'code'), '')


if __name__ == '__main__':
    unittest.main()

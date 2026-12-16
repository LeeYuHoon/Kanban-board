"""The check command finds its own tool and the installed packages; a missing one is not a code error."""
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch

from kanban import dependencies as d
from kanban.validation_worker import profile

ROOT = Path(__file__).resolve().parent.parent


def git(folder, *args):
    subprocess.run(['git', '-C', str(folder), '-c', 'user.name=QA', '-c', 'user.email=qa@example.invalid', *args], check=True, capture_output=True)


class DependencyTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.root = Path(temporary.name).resolve()
        self.project = self.root / 'project'
        self.project.mkdir()
        git(self.project, 'init', '-q')
        (self.project / '.gitignore').write_text('node_modules/\n.venv/\n')
        (self.project / 'package.json').write_text(json.dumps({'scripts': {'test': 'runner'}, 'devDependencies': {'runner': '1', '@scope/tool': '1'}}))
        (self.project / 'app.py').write_text('import declared_lib\nimport helpers\n')
        (self.project / 'helpers.py').write_text('')
        package = self.project / 'node_modules/runner'
        package.mkdir(parents=True)
        (package / 'cli.js').write_text("#!/usr/bin/env node\nconsole.log('runner started')\n")
        (package / 'cli.js').chmod(0o755)
        (self.project / 'node_modules/.bin').mkdir()
        (self.project / 'node_modules/.bin/runner').symlink_to('../runner/cli.js')
        self.copy = self.root / 'copy'
        git(self.project, 'add', '.')
        git(self.project, 'commit', '-qm', 'x')
        git(self.project, 'worktree', 'add', '-q', '--detach', str(self.copy))

    def check(self, *command, project=True):
        env = dict(os.environ, PYTHONPATH=str(ROOT))
        env.pop(d.PROJECT, None)
        if project:
            env[d.PROJECT] = str(self.project)
        result = subprocess.run([sys.executable, '-m', 'kanban.validation_worker', json.dumps(command)], cwd=self.copy, env=env, capture_output=True, text=True)
        events = [json.loads(line) for line in result.stdout.splitlines()]
        return events[-1], ''.join(e['item'].get('text', '') for e in events if 'item' in e)

    @unittest.skipUnless(shutil.which('npm') and shutil.which('sandbox-exec'), 'npm and sandbox-exec are needed')
    def test_npm_runs_the_installed_packages_and_leaves_both_folders_as_they_were(self):
        last, text = self.check('npm', 'test')
        self.assertEqual(last['type'], 'turn.completed', text)
        self.assertIn('runner started', text)
        self.assertFalse((self.copy / 'node_modules').exists())
        self.assertEqual(sorted(p.name for p in (self.project / 'node_modules').iterdir()), ['.bin', 'runner'])

    @unittest.skipUnless(shutil.which('npm') and shutil.which('sandbox-exec'), 'npm and sandbox-exec are needed')
    def test_a_package_that_is_not_installed_is_an_environment_problem(self):
        shutil.rmtree(self.project / 'node_modules')
        last, text = self.check('npm', 'test')
        self.assertEqual(last['error'].get('code'), 'validation_environment', text)
        self.assertIn('"runner"', last['error']['message'])

    @unittest.skipUnless(shutil.which('sandbox-exec'), 'sandbox-exec is needed')
    def test_the_projects_virtual_environment_is_used_read_only(self):
        subprocess.run([sys.executable, '-m', 'venv', '--without-pip', str(self.project / '.venv')], check=True, capture_output=True)
        site = next((self.project / '.venv/lib').glob('python*/site-packages'))
        (site / 'declared_lib.py').write_text('')
        (self.copy / 'test_app.py').write_text('import unittest, app\nclass T(unittest.TestCase):\n def test_it(self): pass\n')
        last, text = self.check('python3', '-m', 'unittest', 'test_app')
        self.assertEqual(last['type'], 'turn.completed', text)
        last, text = self.check('python3', '-c', 'open(%r,"w")' % str(site / 'declared_lib.py'))
        self.assertEqual(last['type'], 'turn.failed', 'the environment itself stays protected')
        last, text = self.check('python3', '-m', 'unittest', 'test_app', project=False)
        self.assertEqual(last['error'].get('code'), 'validation_environment', text)

    @unittest.skipUnless(shutil.which('node') and shutil.which('sandbox-exec'), 'node and sandbox-exec are needed')
    def test_the_browser_checks_server_finds_the_packages_too(self):
        from kanban import browser_check
        (self.project / 'node_modules/runner/package.json').write_text('{"main":"lib.js"}')
        (self.project / 'node_modules/runner/lib.js').write_text("module.exports='from package'")
        (self.copy / 'server.js').write_text("const t=require('runner');require('http').createServer((q,r)=>r.end(t)).listen(process.env.PORT,'127.0.0.1')")
        settings = browser_check.config({'command': ['node', 'server.js'], 'paths': ['/']})
        with patch.dict(os.environ, {d.PROJECT: str(self.project)}), tempfile.TemporaryDirectory() as temporary:
            server = browser_check.Server(self.copy, settings, os.path.realpath(temporary))
            try:
                self.assertIsNone(server.ready(), server.output())
                import urllib.request
                with urllib.request.urlopen('http://127.0.0.1:%d/' % server.port) as reply:
                    self.assertEqual(reply.read(), b'from package')
            finally:
                server.close()
        self.assertFalse((self.copy / 'node_modules').exists())
        shutil.rmtree(self.project / 'node_modules')
        with patch.dict(os.environ, {d.PROJECT: str(self.project)}), patch.object(browser_check, 'chrome', return_value='/x'), self.assertRaises(browser_check.Environment) as stopped:
            browser_check.check(self.copy, None, settings, self.root / 'out')
        self.assertIn('"runner"', str(stopped.exception))

    def test_only_what_the_project_relied_on_counts_as_missing(self):
        missing = lambda output, *args: d.missing(output, self.copy, args or ('npm', 'test'))
        for output in ("Error: Cannot find module 'runner/lib/x'", "Cannot find package '@scope/tool' imported from /x", 'sh: runner: command not found',
                       'sh: 1: runner: not found', "ModuleNotFoundError: No module named 'declared_lib'"):
            self.assertIsNotNone(missing(output), output)
        self.assertIsNotNone(missing('/usr/bin/python3: No module named pytest', 'python3', '-m', 'pytest'))
        self.assertIsNotNone(missing('Error: EPERM: operation not permitted, open \'%s/.tool/config\'' % Path.home().resolve()))
        for output in ("Error: Cannot find module './missing'", "Cannot find module 'invented'", 'sh: invented: command not found', 'AssertionError: 1 != 2',
                       "ModuleNotFoundError: No module named 'helpers.deleted'", "ModuleNotFoundError: No module named 'invented'",
                       'EPERM: operation not permitted, open \'%s/x\'' % self.copy):
            self.assertIsNone(missing(output), output)

    def test_packages_of_a_killed_check_are_replaced_and_foreign_ones_are_kept(self):
        left = self.copy / 'node_modules'
        left.mkdir()
        (left / d.MARKER).touch()
        (left / 'old').touch()
        with d.packages(self.project, self.copy) as copied:
            self.assertEqual(copied, ['node_modules'])
            self.assertFalse((left / 'old').exists())
            self.assertEqual(os.readlink(left / '.bin/runner'), '../runner/cli.js')
        left.mkdir()
        with d.packages(self.project, self.copy) as copied:
            self.assertEqual(copied, [])
        self.assertTrue(left.is_dir())
        left.rmdir()
        (self.copy / '.gitignore').write_text('')
        with d.packages(self.project, self.copy) as copied:
            self.assertEqual(copied, [], 'it would count as a change')

    def test_tool_folders_never_open_the_home_folder(self):
        home = self.root / 'home'
        tools = {'.nvm/versions/node/v1/bin/node': '.nvm/versions/node/v1', 'bin/mine': 'bin', '.local/bin/app': '.local/bin', '.volta/bin/npm': '.volta'}
        (home / '.nvm/versions/node/v1/lib').mkdir(parents=True)
        (home / 'lib').mkdir()
        (home / '.local/lib').mkdir(parents=True)
        with patch.object(Path, 'home', return_value=home):
            for name, folder in tools.items():
                path = home / name
                path.parent.mkdir(parents=True, exist_ok=True)
                path.write_text('')
                path.chmod(0o755)
                self.assertEqual(d.tool_folders(path), [str(home / folder)], name)
        self.assertEqual(d.tool_folders('/bin/ls'), [])

    @unittest.skipUnless(shutil.which('sandbox-exec'), 'sandbox-exec is needed')
    def test_the_profile_opens_only_the_named_folder(self):
        allowed, closed = self.root / 'allowed', self.root / 'closed'
        for folder in (allowed, closed):
            folder.mkdir()
            (folder / 'f').write_text('x')
        with tempfile.TemporaryDirectory() as temporary:
            run = lambda *command: subprocess.run(['sandbox-exec', '-p', profile(self.copy, temporary, [str(allowed)]), *command], capture_output=True).returncode
            self.assertEqual(run('/bin/cat', str(allowed / 'f')), 0)
            self.assertNotEqual(run('/bin/cat', str(closed / 'f')), 0)
            self.assertNotEqual(run('/usr/bin/touch', str(allowed / 'g')), 0)


if __name__ == '__main__':
    unittest.main()

"""Exercise port changes with an isolated app copy and database."""
import json
import os
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path


@unittest.skipUnless(sys.platform == 'darwin', 'The launcher uses macOS launchctl')
class LauncherPortTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory(prefix='kanban-port-test-')
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        source = Path(__file__).resolve().parents[1]
        (self.root / 'bin').mkdir()
        (self.root / 'home').mkdir()
        shutil.copy2(source / 'bin/kanban', self.root / 'bin/kanban')
        shutil.copytree(source / 'kanban', self.root / 'kanban', ignore=shutil.ignore_patterns('__pycache__'))
        shutil.copytree(source / 'web', self.root / 'web')
        self.ports = []
        self.env = dict(os.environ, HOME=str(self.root / 'home'),
                        KANBAN_DB=str(self.root / 'test.sqlite3'),
                        KANBAN_SESSION_ROOTS=json.dumps({'codex': [], 'claude': []}),
                        KANBAN_LABEL='com.kanban.port-switch-test')
        self.env.pop('KANBAN_PORT', None)
        self.addCleanup(self.stop_all)

    def free_port(self):
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', 0))
            port = listener.getsockname()[1]
        self.ports.append(port)
        return port

    def command(self, port, action):
        args = [str(self.root / 'bin/kanban'), action]
        if port is not None:
            args.append(f'KANBAN_PORT={port}')
        result = subprocess.run(args,
                                env=self.env, capture_output=True, timeout=22)
        return result.returncode, result.stdout.decode('utf-8', 'replace'), result.stderr.decode('utf-8', 'replace')

    def healthy(self, port):
        with urllib.request.urlopen(f'http://127.0.0.1:{port}/api/health', timeout=2) as response:
            return json.load(response)['app'] == 'Kanban'

    def test_server_on_another_database_keeps_this_folders_run_permission(self):
        kept = self.root / '.local' / 'execution-access.json'
        kept.parent.mkdir()
        kept.write_text('permission of the running workspace')
        other = self.root / 'other'
        other.mkdir()
        self.env['KANBAN_DB'] = str(other / 'test.sqlite3')
        port = self.free_port()
        code, _, error = self.command(port, 'start')
        self.assertEqual(code, 0, error)
        self.assertEqual(kept.read_text(), 'permission of the running workspace')
        data = json.loads((other / 'execution-access.json').read_text())
        self.assertEqual(data['port'], port)
        # A stand-in Python notes which file `open` reads; the real one would open the user's browser.
        stand_in = self.root / 'python'
        stand_in.write_text('#!/bin/sh\ncase "$2" in *execution-access.json) printf %s "$2" > "' + str(self.root / 'read')
                            + '"; exit 0;; esac\nexec "' + sys.executable + '" "$@"\n')
        stand_in.chmod(0o755)
        self.env['KANBAN_PYTHON'] = str(stand_in)
        code, _, error = self.command(None, 'open')
        self.assertEqual(code, 0, error)
        self.assertEqual(Path((self.root / 'read').read_text()).resolve(), (other / 'execution-access.json').resolve())

    def git(self, *args, cwd=None):
        return subprocess.run(['git', *map(str, args)], cwd=cwd or self.root,
                              capture_output=True, text=True, check=True)

    def git_checkout_with_upstream(self):
        (self.root / 'README.md').write_text('first\n')
        self.git('init', '-b', 'main')
        self.git('config', 'user.name', 'Kanban Test')
        self.git('config', 'user.email', 'kanban@example.invalid')
        self.git('add', 'bin', 'kanban', 'web', 'README.md')
        self.git('commit', '-m', 'Initial')
        remote = self.root / 'upstream.git'
        self.git('init', '--bare', remote)
        self.git('remote', 'add', 'origin', remote)
        self.git('push', '-u', 'origin', 'main')
        publisher = self.root / 'publisher'
        self.git('clone', '-b', 'main', remote, publisher)
        self.git('config', 'user.name', 'Kanban Test', cwd=publisher)
        self.git('config', 'user.email', 'kanban@example.invalid', cwd=publisher)
        return publisher

    def stop_all(self):
        self.command(None, 'stop')

    def launch_direct(self, port, root=None):
        process = subprocess.Popen([sys.executable, '-m', 'kanban', 'serve', '--port', str(port)],
                                   cwd=root or self.root, env=self.env, stdout=subprocess.DEVNULL,
                                   stderr=subprocess.DEVNULL)
        def stop_process():
            if process.poll() is None:
                process.terminate()
            try:
                process.wait(timeout=5)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        self.addCleanup(stop_process)
        for _ in range(50):
            try:
                if self.healthy(port):
                    return process
            except OSError:
                pass
            time.sleep(0.1)
        self.fail(f'Direct server did not start on {port}')

    def test_start_switches_running_server_to_new_port(self):
        first, second = self.free_port(), self.free_port()
        for port in (first, second):
            code, output, error = self.command(port, 'start')
            self.assertEqual(code, 0, output + error)
            self.assertTrue(self.healthy(port))
        with socket.socket() as probe:
            self.assertNotEqual(probe.connect_ex(('127.0.0.1', first)), 0)
        self.assertFalse((self.root / '.local' / f'kanban-{first}.pid').exists())
        self.assertTrue((self.root / '.local' / f'kanban-{second}.pid').exists())

    def test_start_replaces_direct_server_from_this_project(self):
        first, target = self.free_port(), self.free_port()
        process = self.launch_direct(first)
        code, output, error = self.command(target, 'start')
        self.assertEqual(code, 0, output + error)
        process.wait(timeout=5)
        self.assertTrue(self.healthy(target))

    def test_second_direct_server_cannot_start_on_another_port(self):
        first, second = self.free_port(), self.free_port()
        self.launch_direct(first)
        duplicate = subprocess.run([sys.executable, '-m', 'kanban', 'serve', '--port', str(second)],
                                   cwd=self.root, env=self.env, capture_output=True, timeout=8)
        self.assertNotEqual(duplicate.returncode, 0)
        self.assertIn('Kanban이 이미 실행 중입니다', duplicate.stderr.decode())
        self.assertTrue(self.healthy(first))

    def test_start_replaces_server_from_another_installation(self):
        other = self.root / 'other-install'
        other.mkdir()
        shutil.copytree(self.root / 'bin', other / 'bin')
        shutil.copytree(self.root / 'kanban', other / 'kanban')
        shutil.copytree(self.root / 'web', other / 'web')
        previous, target = self.free_port(), self.free_port()
        process = self.launch_direct(previous, other)
        code, output, error = self.command(target, 'start')
        self.assertEqual(code, 0, output + error)
        process.wait(timeout=5)
        self.assertTrue(self.healthy(target))

    def test_start_takes_over_same_port_from_another_installation(self):
        other = self.root / 'other-install'
        other.mkdir()
        shutil.copytree(self.root / 'bin', other / 'bin')
        shutil.copytree(self.root / 'kanban', other / 'kanban')
        shutil.copytree(self.root / 'web', other / 'web')
        port = self.free_port()
        process = self.launch_direct(port, other)
        code, output, error = self.command(port, 'start')
        self.assertEqual(code, 0, output + error)
        process.wait(timeout=5)
        self.assertTrue(self.healthy(port))

    def test_occupied_new_port_leaves_old_server_running(self):
        first, second = self.free_port(), self.free_port()
        code, output, error = self.command(first, 'start')
        self.assertEqual(code, 0, output + error)
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', second))
            listener.listen()
            code, output, error = self.command(second, 'start')
        self.assertNotEqual(code, 0, output + error)
        self.assertIn('다른 프로그램이 쓰고 있습니다', error)
        self.assertTrue(self.healthy(first))
        self.assertEqual((self.root / '.local/port').read_text().strip(), str(first))

    def test_saved_port_is_used_by_later_commands(self):
        port = self.free_port()
        code, output, error = self.command(port, 'start')
        self.assertEqual(code, 0, output + error)
        self.assertEqual((self.root / '.local/port').read_text().strip(), str(port))
        code, output, error = self.command(None, 'status')
        self.assertEqual(code, 0, output + error)
        self.assertIn(f'http://127.0.0.1:{port}', output)
        code, output, error = self.command(None, 'stop')
        self.assertEqual(code, 0, output + error)
        with socket.socket() as probe:
            self.assertNotEqual(probe.connect_ex(('127.0.0.1', port)), 0)
        code, output, error = self.command(None, 'start')
        self.assertEqual(code, 0, output + error)
        self.assertTrue(self.healthy(port))

    def test_doctor_uses_saved_port_without_changing_it(self):
        port = self.free_port()
        code, output, error = self.command(port, 'start')
        self.assertEqual(code, 0, output + error)
        code, output, error = self.command(None, 'doctor')
        self.assertEqual(code, 0, output + error)
        self.assertIn(f'http://127.0.0.1:{port}', output)
        self.assertEqual((self.root / '.local/port').read_text().strip(), str(port))

    def test_only_start_and_restart_accept_port_argument(self):
        for action in ('doctor', 'status', 'stop', 'open', 'install-login'):
            code, output, error = self.command(31229, action)
            self.assertEqual(code, 2, action + output + error)
            self.assertIn('포트 지정은 start와 restart에서만', error)

    def test_restart_switches_running_server_to_new_port(self):
        first, second = self.free_port(), self.free_port()
        code, output, error = self.command(first, 'start')
        self.assertEqual(code, 0, output + error)
        code, output, error = self.command(second, 'restart')
        self.assertEqual(code, 0, output + error)
        with socket.socket() as probe:
            self.assertNotEqual(probe.connect_ex(('127.0.0.1', first)), 0)
        self.assertTrue(self.healthy(second))
        self.assertEqual((self.root / '.local/port').read_text().strip(), str(second))
        code, output, error = self.command(None, 'status')
        self.assertEqual(code, 0, output + error)
        self.assertIn(f'http://127.0.0.1:{second}', output)

    def test_restart_replaces_direct_server_on_same_port(self):
        port = self.free_port()
        process = self.launch_direct(port)
        code, output, error = self.command(port, 'restart')
        self.assertEqual(code, 0, output + error)
        process.wait(timeout=5)
        self.assertTrue(self.healthy(port))
        self.assertEqual((self.root / '.local/port').read_text().strip(), str(port))

    def test_stop_ends_direct_server_started_in_another_terminal(self):
        port = self.free_port()
        process = self.launch_direct(port)
        code, output, error = self.command(None, 'stop')
        self.assertEqual(code, 0, output + error)
        self.assertEqual(process.wait(timeout=5), 0)
        self.assertIn(f'PID {process.pid}', output)
        with self.assertRaises(OSError):
            self.healthy(port)

    def test_stop_ends_both_background_and_direct_servers(self):
        port = self.free_port()
        self.assertEqual(self.command(port, 'start')[0], 0)
        code, output, error = self.command(None, 'stop')
        self.assertEqual(code, 0, output + error)
        with self.assertRaises(OSError):
            self.healthy(port)
        process = self.launch_direct(port)
        code, output, error = self.command(None, 'status')
        self.assertIn('직접 실행한 터미널', output)
        code, output, error = self.command(None, 'stop')
        self.assertEqual(code, 0, output + error)
        process.wait(timeout=5)
        self.assertIn('실행 중이 아닙니다', self.command(None, 'status')[1])

    def test_restart_collision_reports_pid_and_preserves_old_server(self):
        first, second = self.free_port(), self.free_port()
        code, output, error = self.command(first, 'start')
        self.assertEqual(code, 0, output + error)
        with socket.socket() as listener:
            listener.bind(('127.0.0.1', second))
            listener.listen()
            code, output, error = self.command(second, 'restart')
        self.assertNotEqual(code, 0, output + error)
        self.assertIn(f'포트 {second}를 다른 프로그램이 쓰고 있습니다(PID ', error)
        self.assertIn("./kanban restart KANBAN_PORT='포트번호'", error)
        self.assertTrue(self.healthy(first))
        self.assertEqual((self.root / '.local/port').read_text().strip(), str(first))

    def test_old_pid_file_is_migrated_on_start(self):
        first, second = self.free_port(), self.free_port()
        code, output, error = self.command(first, 'start')
        self.assertEqual(code, 0, output + error)
        state = self.root / '.local'
        (state / f'kanban-{first}.pid').rename(state / f'kankan-{first}.pid')
        code, output, error = self.command(second, 'start')
        self.assertEqual(code, 0, output + error)
        self.assertFalse((state / f'kankan-{first}.pid').exists())
        self.assertTrue(self.healthy(second))

    def test_update_pulls_backs_up_and_restarts_but_refuses_dirty_code(self):
        publisher = self.git_checkout_with_upstream()
        port = self.free_port()
        code, output, error = self.command(port, 'start')
        self.assertEqual(code, 0, output + error)
        self.assertEqual((self.root / '.local/db-path').read_text().strip(), str(self.root / 'test.sqlite3'))
        self.env.pop('KANBAN_DB')  # Later invocations must retain the original DB.
        (self.root / 'README.md').write_text('local edit\n')
        code, output, error = self.command(None, 'update')
        self.assertNotEqual(code, 0, output + error)
        self.assertIn('수정된 프로젝트 파일', error)
        self.assertTrue(self.healthy(port))
        (self.root / 'README.md').write_text('first\n')
        (publisher / 'README.md').write_text('second\n')
        self.git('add', 'README.md', cwd=publisher)
        self.git('commit', '-m', 'Update', cwd=publisher)
        self.git('push', cwd=publisher)
        code, output, error = self.command(None, 'update')
        self.assertEqual(code, 0, output + error)
        self.assertEqual((self.root / 'README.md').read_text(), 'second\n')
        self.assertTrue(self.healthy(port))
        self.assertFalse((self.root / '.local/kanban.sqlite3').exists())
        backups = list((self.root / '.local/backups').glob('pre-update-*.sqlite3.??????'))
        self.assertEqual(len(backups), 1)
        self.assertGreater(backups[0].stat().st_size, 0)
        code, output, error = self.command(None, 'update')
        self.assertEqual(code, 0, output + error)
        self.assertEqual(len(list((self.root / '.local/backups').glob('pre-update-*.sqlite3.??????'))), 1)

    def test_update_backs_up_after_manual_git_pull(self):
        publisher = self.git_checkout_with_upstream()
        port = self.free_port()
        code, output, error = self.command(port, 'start')
        self.assertEqual(code, 0, output + error)
        applied = (self.root / '.local/applied-head').read_text().strip()
        (publisher / 'README.md').write_text('manually pulled\n')
        self.git('add', 'README.md', cwd=publisher)
        self.git('commit', '-m', 'Manual update', cwd=publisher)
        self.git('push', cwd=publisher)
        self.git('pull', '--ff-only')
        self.assertNotEqual(self.git('rev-parse', 'HEAD').stdout.strip(), applied)
        code, output, error = self.command(None, 'update')
        self.assertEqual(code, 0, output + error)
        self.assertTrue(self.healthy(port))
        self.assertEqual(len(list((self.root / '.local/backups').glob('pre-update-*.sqlite3.??????'))), 1)
        self.assertEqual((self.root / '.local/applied-head').read_text().strip(), self.git('rev-parse', 'HEAD').stdout.strip())

    def test_update_backup_failure_does_not_apply_code(self):
        publisher = self.git_checkout_with_upstream()
        (self.root / 'test.sqlite3').write_bytes(b'not a SQLite database')
        (publisher / 'README.md').write_text('next\n')
        self.git('add', 'README.md', cwd=publisher)
        self.git('commit', '-m', 'Next', cwd=publisher)
        self.git('push', cwd=publisher)
        original = self.git('rev-parse', 'HEAD').stdout.strip()
        code, output, error = self.command(None, 'update')
        self.assertNotEqual(code, 0, output + error)
        self.assertIn('백업·검증에 실패', error)
        self.assertEqual(self.git('rev-parse', 'HEAD').stdout.strip(), original)
        self.assertFalse(list((self.root / '.local/backups').glob('pre-update-*.sqlite3.??????')))


if __name__ == '__main__':
    unittest.main()

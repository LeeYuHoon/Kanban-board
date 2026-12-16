import fcntl
import hashlib
from pathlib import Path
import tempfile
import unittest

from kanban.git_setup import baseline, call, IGNORE_MARKER


class GitSetupTests(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.root = Path(self.tmp.name).resolve()
        self.project = self.root / 'project'
        self.project.mkdir()
        self.state = self.root / 'state'
        self.state.mkdir()

    def test_new_project_snapshot_exclusions_identity_and_repeat(self):
        files = {'app.py': 'print(1)', '.env': 'secret', 'private.key': 'key',
                 'node_modules/a/index.js': 'dependency', '.gitignore': 'custom.tmp\n',
                 'custom.tmp': 'local'}
        for name, content in files.items():
            path = self.project / name
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_text(content)
        messages = []
        first = baseline(self.project, self.state, messages.append)
        tracked = call(self.project, 'ls-tree', '-r', '--name-only', 'HEAD').stdout.decode().splitlines()
        self.assertEqual(tracked, ['.gitignore', 'app.py'])
        self.assertEqual(call(self.project, 'remote').stdout, b'')
        self.assertEqual(call(self.project, 'show', '-s', '--format=%an <%ae>').stdout.strip(),
                         b'AI Workspace <workspace@localhost>')
        for name, content in files.items():
            if name != '.gitignore': self.assertEqual((self.project / name).read_text(), content)
        self.assertTrue((self.project / '.gitignore').read_text().startswith('custom.tmp\n'))
        self.assertEqual(baseline(self.project, self.state), first)
        self.assertEqual((self.project / '.gitignore').read_text().count(IGNORE_MARKER), 1)
        self.assertTrue(any('최초 커밋' in m for m in messages))

    def test_empty_and_unborn_projects(self):
        for initialized in (False, True):
            with self.subTest(initialized=initialized):
                folder = self.root / str(initialized)
                folder.mkdir()
                if initialized: self.assertEqual(call(folder, 'init').returncode, 0)
                commit = baseline(folder, self.state)
                self.assertEqual(len(commit), 40)
                self.assertEqual(call(folder, 'status', '--porcelain').stdout, b'')

    def test_existing_history_and_changes_are_not_committed(self):
        before = baseline(self.project, self.state)
        ignore = (self.project / '.gitignore').read_bytes()
        (self.project / 'user.txt').write_text('keep')
        call(self.project, 'add', 'user.txt')
        index = call(self.project, 'ls-files', '--stage').stdout
        with self.assertRaisesRegex(ValueError, 'Git 변경'):
            baseline(self.project, self.state)
        self.assertEqual(call(self.project, 'rev-parse', 'HEAD').stdout.decode().strip(), before)
        self.assertEqual(call(self.project, 'ls-files', '--stage').stdout, index)
        self.assertEqual((self.project / '.gitignore').read_bytes(), ignore)

    def test_nested_broken_and_staged_unborn_repositories(self):
        baseline(self.project, self.state)
        nested = self.project / 'nested'; nested.mkdir()
        with self.assertRaisesRegex(ValueError, '최상위'):
            baseline(nested, self.state)
        self.assertFalse((nested / '.git').exists())
        broken = self.root / 'broken'; broken.mkdir()
        (broken / '.git').write_text('invalid')
        with self.assertRaisesRegex(ValueError, '기존 Git'):
            baseline(broken, self.state)
        self.assertEqual((broken / '.git').read_text(), 'invalid')
        staged = self.root / 'staged'; staged.mkdir(); call(staged, 'init')
        (staged / 'user.txt').write_text('staged'); call(staged, 'add', '.')
        (staged / 'user.txt').write_text('unstaged')
        with self.assertRaisesRegex(ValueError, '스테이징'):
            baseline(staged, self.state)
        self.assertEqual(call(staged, 'show', ':user.txt').stdout, b'staged')
        self.assertEqual((staged / 'user.txt').read_text(), 'unstaged')

    def test_project_lock_and_symlink_ignore(self):
        lock = self.state / ('apply-' + hashlib.sha256(str(self.project).encode()).hexdigest() + '.lock')
        with lock.open('a') as file:
            fcntl.flock(file, fcntl.LOCK_EX)
            with self.assertRaisesRegex(ValueError, '다른 작업'):
                baseline(self.project, self.state)
            self.assertFalse((self.project / '.git').exists())
        target = self.root / 'other-ignore'; target.write_text('keep')
        (self.project / '.gitignore').symlink_to(target)
        with self.assertRaisesRegex(ValueError, '일반 파일'):
            baseline(self.project, self.state)
        self.assertEqual(target.read_text(), 'keep')

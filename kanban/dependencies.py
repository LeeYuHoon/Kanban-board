"""What a check command needs besides the work copy: its own tool and the packages the user already installed.

A work copy holds only tracked files and the check has no network, so nothing can be installed there.
Nothing here writes to the original project: node_modules is cloned into the work copy for the time of the
check, and a Python virtual environment is used in place, read-only.
"""
import contextlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys

# Passed by the execution worker; removed again before the user's command starts.
PROJECT = 'KANBAN_CHECK_PROJECT'
MARKER = '.kanban-copied'
CLOSED = ('/Users', '/Volumes', '/private/tmp', '/private/var/folders')  # what the check profile hides
# Their commands are small launchers that start the real tool from elsewhere in the same folder.
MANAGERS = ('.volta', '.asdf', '.pyenv', '.nodenv', '.bun', '.proto')
PYTHON = ('python3', 'python', 'pytest')


def _install(path):
    """The smallest folder that makes a command found at `path` work; never the home folder itself."""
    home = Path.home().resolve()
    if path.is_relative_to(home):
        top = path.relative_to(home).parts[0]
        if top in MANAGERS:
            return home / top
    if path.parent.name != 'bin':
        return path
    root = path.parent.parent
    deep = not path.is_relative_to(home) or len(root.relative_to(home).parts) >= 2
    return root if deep and (root / 'lib').is_dir() else path.parent


def tool_folders(*commands):
    """Folders outside the work copy that the check may read so that these commands can start."""
    found = []
    for command in commands:
        path = shutil.which(str(command))
        for _ in range(10):
            if not path:
                break
            path = Path(os.path.abspath(path))
            place = Path(os.path.realpath(path.parent)) / path.name
            if any(place.is_relative_to(prefix) for prefix in CLOSED):
                found.append(_install(place))
            path = path.parent / os.readlink(path) if path.is_symlink() else None
    return [str(item) for item in dict.fromkeys(found)]


def environment(args, project):
    """(executable, folders to read) for a check command; a project's own virtual environment comes first."""
    name = args[0]
    if project and name in PYTHON:
        for folder in ('.venv', 'venv'):
            root = Path(project) / folder
            command = root / 'bin' / name
            if (root / 'pyvenv.cfg').is_file() and os.access(command, os.X_OK):
                return str(command), [str(root.resolve()), *tool_folders(command, root / 'bin' / 'python')]
    executable = shutil.which(name)
    if executable == '/usr/bin/python3':
        executable = sys.executable
    if not executable:
        return None, []
    folders = tool_folders(executable, *(('node',) if name in ('npm', 'pnpm', 'yarn') else ()))
    corepack = Path.home() / '.cache/node/corepack'
    if name in ('pnpm', 'yarn') and corepack.is_dir():
        folders.append(str(corepack.resolve()))
    return executable, folders


def _git(folder, *args):
    result = subprocess.run(['git', '-C', str(folder), *args], capture_output=True, timeout=30)
    return result.stdout if result.returncode == 0 else b''


@contextlib.contextmanager
def packages(project, target):
    """Clone the project's ignored node_modules folders into `target` while a check runs.

    A private copy, not a link: a check may write to it, and a link would count as a change of the work copy.
    It is removed afterwards, so an AI step never sees or edits it.
    """
    target, made = Path(target), []
    try:
        if project and Path(project).resolve() != target.resolve():
            listed = _git(project, 'ls-files', '-z', '--others', '--ignored', '--exclude-standard', '--directory')
            for entry in listed.split(b'\0'):
                name = os.fsdecode(entry).rstrip('/')
                source, copy = Path(project) / name, target / name
                if Path(name).name != 'node_modules' or 'node_modules' in Path(name).parent.parts or source.is_symlink() or not copy.parent.is_dir():
                    continue
                if (copy / MARKER).is_file():
                    shutil.rmtree(copy)  # left behind by a check that was killed
                if copy.exists() or copy.is_symlink():
                    continue
                if (target / '.git').exists() and not _git(target, 'check-ignore', name + '/'):
                    continue  # it would count as part of the change
                made.append(copy)
                copy.mkdir()
                (copy / MARKER).touch()
                # -c clones on APFS: no extra space, and only seconds even for large folders.
                result = subprocess.run(['/bin/cp', '-cRp', str(source) + '/.', str(copy)], capture_output=True, timeout=300)
                if result.returncode:
                    raise ValueError('설치된 패키지를 검증용으로 복제하지 못했습니다: ' + name)
        yield [str(path.relative_to(target)) for path in made]
    finally:
        for path in made:
            shutil.rmtree(path, ignore_errors=True)


def _plain(name):
    return re.sub(r'[-_.]+', '-', name).lower()


def _manifests(workspace, pattern):
    names = _git(workspace, 'ls-files', '-z', '--cached', '--others', '--exclude-standard', '--', pattern).split(b'\0')
    for name in names[:50]:
        path = Path(workspace) / os.fsdecode(name)
        if name and path.is_file() and path.stat().st_size < 2_000_000:
            yield path.read_text(encoding='utf-8', errors='replace')


def _node_packages(workspace):
    result = set()
    for text in _manifests(workspace, '*package.json'):
        try:
            value = json.loads(text)
        except ValueError:
            continue
        for key in ('dependencies', 'devDependencies', 'optionalDependencies', 'peerDependencies'):
            if isinstance(value, dict) and isinstance(value.get(key), dict):
                result.update(value[key])
    return result


def missing(output, workspace, args, installed=None):
    """The reason when a failed check stopped for something that is not installed here, otherwise None.

    Only what the project itself already relied on or declares counts. A package the AI used without declaring
    it, and a local module that does not exist, stay code errors that go back to the code step.
    """
    output = re.sub(r'\x1b\[[0-9;]*m', '', output)
    workspace = Path(workspace)
    installed = Path(installed or workspace)
    known = lambda *query: bool(_git(workspace, 'grep', '-l', '-I', *query))
    reason = lambda name: ('검증에 필요한 "%s"이(가) 설치되어 있지 않습니다. 코드 오류가 아니므로 자동 수정은 시작하지 않았습니다. '
                           '원본 프로젝트 폴더에 설치한 뒤 재개하세요. 원본의 파일이 바뀌면 반영할 수 없으니 npm은 --no-save로 설치하세요.' % name)
    for name in re.findall(r"""Cannot find (?:module|package) ['"]([^'"\n]+)['"]""", output):
        if name.startswith(('.', '/', 'file:', 'node:')):
            continue
        name = '/'.join(name.split('/')[:2 if name.startswith('@') else 1])
        if name in _node_packages(workspace) and not (installed / 'node_modules' / name).exists():
            return reason(name)
    for name in re.findall(r'No module named [\'"]?([A-Za-z_]\w*)', output):
        tracked = _git(workspace, 'ls-tree', '-r', '--name-only', '-z', 'HEAD') + _git(workspace, 'ls-files', '-z', '--others', '--exclude-standard')
        if any(part in (name, name + '.py') for path in tracked.split(b'\0') for part in os.fsdecode(path).split('/')):
            continue  # a module of the project itself
        declared = any(_plain(name) in re.split(r'[^a-z0-9-]+', _plain_text(text))
                       for pattern in ('*requirements*.txt', '*pyproject.toml', '*setup.py', '*setup.cfg', '*Pipfile') for text in _manifests(workspace, pattern))
        if name in args or declared or known('-E', r'^[[:space:]]*(import|from)[[:space:]]+' + name + r'([[:space:].,]|$)', 'HEAD', '--', '*.py'):
            return reason(name)
    for name in re.findall(r'(?m)^(?:/bin/)?(?:sh|bash|zsh|env|make)(?:\[\d+\])?: (?:line \d+: |\d+: )?([\w.@/+-]+): (?:command not found|not found|No such file or directory)\s*$', output):
        if '/' not in name and (name in _node_packages(workspace) or known('-w', '-F', '-e', name, 'HEAD')):
            return reason(name)
    home = str(Path.home().resolve())
    for line in output.splitlines():
        if re.search(r'EPERM|[Oo]peration not permitted', line):
            for path in re.findall(re.escape(home) + r'/[^\s\'":,)]+', line):
                if not Path(path).is_relative_to(workspace.resolve()):
                    return '검증 환경이 작업본 밖의 파일을 막아 명령을 실행하지 못했습니다: ' + path[:300] + ' 코드 오류가 아니므로 자동 수정은 시작하지 않았습니다.'
    return None


def _plain_text(text):
    return re.sub(r'[_.]+', '-', text).lower()

"""Prepare a local baseline before creating an isolated execution worktree."""
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess


IGNORE_MARKER = '# AI Workspace: local files excluded from the initial snapshot'
IGNORE_RULES = '''.DS_Store
.env
.env.*
*.pem
*.key
.ssh/
.aws/
.config/
credentials.json
secrets.json
node_modules/
.venv/
venv/
__pycache__/
*.pyc
.local/
'''


# Reports this app writes into the project (research and task reports) are the user's reading copies,
# not source changes: they neither block a run nor count as "the original changed".
REPORT_FOLDERS = ('research-reports', 'task-reports')
UNTOUCHED = ('--', '.') + tuple(':(exclude)' + folder for folder in REPORT_FOLDERS)


def call(project, *args):
    try:
        return subprocess.run(['git', '-c', 'core.hooksPath=/dev/null', '-C', str(project), *args],
                              capture_output=True, timeout=60)
    except FileNotFoundError:
        raise ValueError('Git이 설치되어 있지 않습니다. Git 설치 후 다시 실행하세요.') from None
    except subprocess.TimeoutExpired:
        raise ValueError('Git 준비 시간이 초과되었습니다. 폴더 크기·권한을 확인한 뒤 재개하세요.') from None


def require(project, *args, error):
    result = call(project, *args)
    if result.returncode:
        raise ValueError(error)
    return result.stdout.decode('utf-8', 'replace').strip()


def baseline(project, state_dir, report=lambda message: None):
    project = Path(project).resolve()
    lock = Path(state_dir) / ('apply-' + hashlib.sha256(str(project).encode()).hexdigest() + '.lock')
    # Shared with original-file application, and across concurrent tasks for this project.
    with lock.open('a') as stream:
        try:
            fcntl.flock(stream, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError('다른 작업이 이 프로젝트를 준비하거나 반영 중입니다. 잠시 후 재개하세요.') from None
        root = call(project, 'rev-parse', '--show-toplevel')
        if root.returncode:
            # Never turn a broken repository or a child of another repository into a new one.
            if any(os.path.lexists(p / '.git') for p in (project, *project.parents)) or not call(project, 'rev-parse', '--git-dir').returncode:
                raise ValueError('기존 Git 저장소를 읽지 못했습니다. .git 상태·폴더 권한을 확인하세요.')
            report('Git 저장소가 없어 로컬 저장소를 준비합니다.\n')
            require(project, 'init', '--template=', error='Git 저장소를 만들지 못했습니다. 폴더 쓰기 권한을 확인하세요.')
        elif Path(root.stdout.decode().strip()).resolve() != project:
            raise ValueError('프로젝트 폴더를 Git 저장소의 최상위 폴더로 지정하세요.')

        head = call(project, 'rev-parse', '--verify', 'HEAD')
        if head.returncode:
            # Only an unborn repository qualifies, not an unreadable existing history.
            branch = call(project, 'symbolic-ref', '-q', 'HEAD')
            refs = call(project, 'show-ref')
            if branch.returncode or refs.returncode != 1 or refs.stdout:
                raise ValueError('기존 Git 이력을 확인하지 못했습니다. 저장소 상태를 확인하세요.')
            if require(project, 'ls-files', error='Git 파일 목록을 읽지 못했습니다.'):
                raise ValueError('최초 커밋 전 스테이징된 파일이 있습니다. 기존 선택을 보호하려면 먼저 커밋한 뒤 재개하세요.')
            ignore = project / '.gitignore'
            if ignore.is_symlink() or (ignore.exists() and not ignore.is_file()):
                raise ValueError('.gitignore가 일반 파일이 아닙니다. 파일 상태를 확인하세요.')
            # Preserve existing rules, with local-only exclusions appended last.
            with ignore.open('a+b') as file:
                file.seek(0)
                original = file.read()
                block = (IGNORE_MARKER + '\n' + IGNORE_RULES).encode()
                if not original.endswith(block):
                    file.write((b'\n' if original and not original.endswith(b'\n') else b'') + block)
            report('현재 파일로 최초 커밋을 준비합니다. .env·키 파일·의존성 폴더 등은 제외합니다.\n')
            require(project, 'add', '--all', error='최초 파일 기록을 준비하지 못했습니다. 파일 권한·Git 상태를 확인하세요.')
            require(project, '-c', 'user.name=AI Workspace', '-c', 'user.email=workspace@localhost',
                    '-c', 'commit.gpgSign=false', 'commit', '--allow-empty', '-m', 'Initialize project for AI Workspace',
                    error='최초 커밋을 만들지 못했습니다. Git 상태를 확인하세요. 원본 파일은 유지됩니다.')
            report('로컬 Git 저장소와 최초 커밋을 준비했습니다. 외부 업로드는 하지 않습니다.\n')

        status = require(project, 'status', '--porcelain', *UNTOUCHED, error='Git 변경 상태를 읽지 못했습니다.')
        if status:
            raise ValueError('저장하지 않은 Git 변경이 있습니다. 커밋하거나 정리한 뒤 실행하세요.')
        return require(project, 'rev-parse', '--verify', 'HEAD', error='기준 커밋을 확인하지 못했습니다.')

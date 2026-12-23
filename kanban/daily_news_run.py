"""데일리뉴스 실행기: 컴퓨터마다 모드 하나로 launchd에 등록한다.

- collect(매일 수집): 평일 지정 시각에 아래 순서로 수집한다.
- receive(받아보기만): 켜져 있는 동안 30분마다 보관 저장소를 받아오기만 한다. Claude는 쓰지 않는다.
- off(사용 안 함): 등록하지 않는다.

순서: 보관 저장소 받아오기 → 오늘 파일이 있으면 끝 → Claude Code로 수집 → 형식 확인 →
저장·커밋·push. Claude에게는 웹 검색·읽기만 허용하고, 파일과 git은 이 실행기가 다룬다.
두 컴퓨터가 같은 저장소를 쓰므로, 먼저 올라간 오늘 파일이 있으면 내 결과는 버린다.
결과는 컴퓨터마다 daily-news-status.json에 남겨 앱 화면에 보여준다.
"""
import json
import os
import plistlib
import shlex
import shutil
import socket
import subprocess
import sys
import tempfile
from datetime import datetime, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

from . import daily_news
from .store import ROOT

SEOUL = ZoneInfo('Asia/Seoul')
LABEL = 'com.kanban.daily-news'
PLIST = Path.home() / 'Library' / 'LaunchAgents' / (LABEL + '.plist')
PROMPT = ROOT / 'docs' / 'daily-news-prompt.md'
REPO = 'https://github.com/LeeYuHoon/daily-news.git'
MODES = {'collect': '매일 수집', 'receive': '받아보기만', 'off': '사용 안 함'}
RECEIVE_EVERY = 30 * 60
CLAUDE_TIMEOUT = 45 * 60
MAX_BACKFILL = timedelta(days=7)


def data_dir():
    db = os.environ.get('KANBAN_DB')
    return Path(db).expanduser().resolve().parent if db and db != '@default' else ROOT / '.local'


def folder():
    return data_dir() / 'daily-news'


def status_path():
    return data_dir() / 'daily-news-status.json'


def config_path():
    return data_dir() / 'daily-news-config.json'


def config():
    try:
        value = json.loads(config_path().read_text(encoding='utf-8'))
        return value if isinstance(value, dict) else {}
    except (OSError, ValueError):
        return {}


def ensure_archive(repo=None):
    """보관 저장소를 받아 둔다. 이미 있으면 그대로 쓴다."""
    if (folder() / '.git').is_dir():
        return
    if folder().exists() and any(folder().iterdir()):
        raise ValueError('보관 폴더가 git 저장소가 아닌데 비어 있지도 않습니다: ' + str(folder()))
    done = subprocess.run(['git', 'clone', '-q', repo or config().get('repo') or REPO, str(folder())],
                          capture_output=True, text=True, timeout=300)
    if done.returncode:
        raise ValueError('보관 저장소를 받지 못했습니다. GitHub 로그인(gh auth status)을 확인하세요.\n' + done.stderr.strip()[:300])


def save_status(result, message, **extra):
    value = dict(result=result, message=message, at=datetime.now(SEOUL).isoformat(timespec='seconds'),
                 computer=socket.gethostname().split('.')[0], **extra)
    status_path().write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding='utf-8')
    print(f"[{value['at']}] {result}: {message}", flush=True)
    return value


def git(*args, check=True):
    done = subprocess.run(['git', '-C', str(folder()), *args], capture_output=True, text=True, timeout=120)
    if check and done.returncode:
        raise RuntimeError('git ' + args[0] + ' 실패: ' + (done.stderr or done.stdout).strip()[:300])
    return done


def since(now):
    """마지막 보관 이후부터 모은다. 처음이면 24시간, 오래 비었으면 7일까지만."""
    latest = None
    for path in sorted(folder().glob('*.json'), reverse=True):
        try:
            stamp = datetime.fromisoformat(json.loads(path.read_text(encoding='utf-8'))['generated_at'])
            latest = stamp if stamp.tzinfo else stamp.replace(tzinfo=SEOUL)
            break
        except (ValueError, KeyError, TypeError, OSError):
            continue
    start = latest or now - timedelta(hours=24)
    return max(start, now - MAX_BACKFILL)


def prompt(today, start):
    return PROMPT.read_text(encoding='utf-8') + f"""

[이번 실행 — 위 [내 설정]보다 우선]

- 오늘 날짜: {today} (한국 시간)
- 수집 기간: {start.isoformat(timespec='minutes')} 이후 공개된 자료 (마지막 보관 이후. 1절의 '최근 24시간'을 이 기간으로 바꿔 적용한다)
- 받아볼 직군: 개발/PO·PM, 디자인, 마케터 (dev, design, marketing 모두)
- 직군별 뉴스 개수: 약 5~8건. 수집 기간이 길어도 이 개수를 넘기지 않고 중요한 소식만 고른다.
- 저장: 파일을 직접 쓰지 않는다. 4절 구조의 JSON 하나만 최종 답변으로 출력한다. date는 {today}, generated_at은 지금 시각(+09:00). 실행기가 검사 후 저장한다.
"""


def extract(text):
    start, end = text.find('{'), text.rfind('}')
    if start < 0 or end < start:
        raise ValueError('결과에서 JSON을 찾지 못했습니다.')
    return json.loads(text[start:end + 1])


def collect(today, start):
    with tempfile.TemporaryDirectory() as work:
        done = subprocess.run(['claude', '-p', prompt(today, start), '--output-format', 'json',
                               '--permission-mode', 'dontAsk', '--allowedTools', 'WebSearch', 'WebFetch',
                               '--no-session-persistence'],
                              cwd=work, capture_output=True, text=True, timeout=CLAUDE_TIMEOUT)
        try:
            outer = json.loads(done.stdout)
        except ValueError:
            outer = None
        if not isinstance(outer, dict) or done.returncode or outer.get('is_error'):
            reason = str(outer.get('result')) if isinstance(outer, dict) and outer.get('result') else (done.stderr or done.stdout)
            hint = ' · 터미널에서 claude auth login으로 로그인하세요.' if 'authenticat' in reason.lower() or 'login' in reason.lower() else ''
            raise RuntimeError('Claude Code 실행 실패: ' + reason.strip()[:300] + hint)
        value = extract(outer.get('result') or '')
        value['date'] = value.get('date') or today
        check = Path(work) / (today + '.json')
        check.write_text(json.dumps(value, ensure_ascii=False, indent=1), encoding='utf-8')
        day = daily_news.read(check)   # 화면과 같은 규칙으로 확인한다.
        if not day['sections']:
            raise ValueError('직군별 소식이 비어 있습니다.')
        return value, day


def publish(today, value):
    target = folder() / (today + '.json')
    target.write_text(json.dumps(value, ensure_ascii=False, indent=1) + '\n', encoding='utf-8')
    git('add', target.name)
    git('commit', '-q', '-m', f'Daily news {today} ({socket.gethostname().split(".")[0]})')
    if git('push', '-q', check=False).returncode == 0:
        return True
    git('fetch', '-q')
    if git('cat-file', '-e', f'origin/main:{target.name}', check=False).returncode == 0:
        git('reset', '-q', '--hard', 'origin/main')   # 다른 컴퓨터가 먼저 올렸다: 그쪽을 쓴다.
        return False
    git('rebase', '-q', 'origin/main')
    git('push', '-q')
    return True


def run(force=False):
    now = datetime.now(SEOUL)
    today = now.date().isoformat()
    if now.weekday() >= 5 and not force:
        return save_status('skipped', '주말에는 수집하지 않습니다. 월요일에 주말 소식까지 모읍니다.')
    if not (folder() / '.git').is_dir():
        return save_status('failed', '보관 저장소가 없습니다: ' + str(folder()))
    try:
        git('pull', '-q', '--rebase')
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        return save_status('failed', '받아오기 실패 · ' + str(exc))
    at = config().get('at')
    # 로그인·재등록 때의 실행이 새벽에 몇 시간치만 모아 오늘 파일을 차지하지 않게 한다.
    if at and not force and (now.hour, now.minute) < parse_time(at):
        return save_status('skipped', f'예정 시각({at}) 전입니다. 그때 수집합니다.', date=today)
    if (folder() / (today + '.json')).exists():
        return save_status('skipped', '오늘 뉴스는 이미 보관돼 있습니다.', date=today)
    start = since(now)
    save_status('running', '수집 중입니다.', date=today)
    try:
        value, day = collect(today, start)
        mine = publish(today, value)
    except (RuntimeError, ValueError, OSError, subprocess.TimeoutExpired, json.JSONDecodeError) as exc:
        return save_status('failed', str(exc)[:400], date=today)
    total = sum(len(items) for items in day['sections'].values())
    return save_status('succeeded', f'{total}건 수집' if mine else '다른 컴퓨터가 먼저 올린 뉴스를 받았습니다.', date=today)


def receive():
    if not (folder() / '.git').is_dir():
        return save_status('failed', '보관 저장소가 없습니다: ' + str(folder()))
    try:
        git('pull', '-q', '--rebase')
    except (RuntimeError, subprocess.TimeoutExpired) as exc:
        return save_status('failed', '받아오기 실패 · ' + str(exc))
    dates = sorted(p.stem for p in folder().glob('*.json') if daily_news.DATE.match(p.stem))
    return save_status('received', f'{len(dates)}일치 보관 · 최신 {dates[-1]}' if dates else '아직 보관된 뉴스가 없습니다.',
                       date=dates[-1] if dates else '')


def environment():
    """launchd에 넘길 환경. launchd에는 셸 환경이 없어 직접 넣어야 같은 로그인으로 실행된다."""
    # USER·LOGNAME이 없으면 Claude Code가 키체인의 로그인을 찾지 못한다.
    env = {'PATH': os.environ.get('PATH', '/usr/bin:/bin'), 'HOME': str(Path.home()),
           'USER': os.environ.get('USER') or Path.home().name,
           'LOGNAME': os.environ.get('LOGNAME') or os.environ.get('USER') or Path.home().name}
    # 원격 수집기 등록과 같이, 지금 쓰는 Claude 설정 위치를 넘긴다.
    if os.environ.get('CLAUDE_CONFIG_DIR'):
        env['CLAUDE_CONFIG_DIR'] = os.environ['CLAUDE_CONFIG_DIR']
    return env


def plist_for(mode, at, env=None):
    log = str(data_dir() / 'daily-news.log')
    plist = {'Label': LABEL, 'ProgramArguments': [str(ROOT / 'bin' / 'daily-news'), 'run' if mode == 'collect' else 'receive'],
             # 꺼져 있던 날은 로그인할 때 한 번 확인한다. 수집은 예정 시각 전이거나 오늘 파일이 있으면 바로 끝난다.
             'RunAtLoad': True, 'StandardOutPath': log, 'StandardErrorPath': log,
             'EnvironmentVariables': dict(env or environment())}
    if mode == 'collect':
        hour, minute = at
        plist['StartCalendarInterval'] = [{'Weekday': d, 'Hour': hour, 'Minute': minute} for d in range(1, 6)]
    else:
        plist['StartInterval'] = RECEIVE_EVERY
    return plist


def parse_time(at):
    try:
        hour, minute = (int(x) for x in at.split(':'))
    except ValueError:
        hour = minute = -1
    if not (0 <= hour < 24 and 0 <= minute < 60):
        raise ValueError('시간은 HH:MM 형식입니다. 예: 08:30')
    return hour, minute


def install(mode='collect', at='08:30', repo=None, keep_env=False):
    """등록을 바꾼다. keep_env는 화면(서버)에서 바꿀 때 쓴다: 서버 프로세스의 환경에는
    터미널에서 등록할 때의 Claude 설정 위치가 없을 수 있으므로, 처음 등록한 환경을 그대로 쓴다."""
    if mode not in MODES:
        raise ValueError('모드는 collect, receive, off 중 하나입니다.')
    time = parse_time(at) if mode == 'collect' else None
    saved = config()
    env = saved.get('env') if keep_env and isinstance(saved.get('env'), dict) else environment()
    value = {'mode': mode, 'repo': repo or saved.get('repo') or REPO, 'env': env}
    at_text = f'{time[0]:02d}:{time[1]:02d}' if time else saved.get('at')
    if at_text:
        value['at'] = at_text   # 꺼 두어도 시각을 기억해 다시 켤 때 쓴다.
    if mode != 'off':
        ensure_archive(value['repo'])
    unload()
    if mode == 'off':
        PLIST.unlink(missing_ok=True)
    else:
        PLIST.parent.mkdir(parents=True, exist_ok=True)
        PLIST.write_bytes(plistlib.dumps(plist_for(mode, time, env)))
    config_path().write_text(json.dumps(value, ensure_ascii=False), encoding='utf-8')
    if mode != 'off':
        subprocess.run(['launchctl', 'bootstrap', f'gui/{os.getuid()}', str(PLIST)], check=True, capture_output=True)
    when = f"평일 {value['at']}" if time else '켜져 있는 동안 30분마다' if mode == 'receive' else ''
    print(f"데일리뉴스: {MODES[mode]}" + (f' · {when}' if when else '') + f" · 로그 {data_dir() / 'daily-news.log'}")
    return {'mode': mode, 'time': value.get('at', '')}


def checks(mode='collect'):
    """이 컴퓨터가 고른 모드로 돌 수 있는지 본다. 막히면 무엇을 하면 되는지 함께 돌려준다.
    receive는 GitHub만, collect는 GitHub와 Claude 로그인이 필요하다. 개인 정보(이메일 등)는 돌려주지 않는다."""
    if mode not in MODES:
        raise ValueError('모드는 collect, receive, off 중 하나입니다.')
    result = {}
    if mode != 'off':
        result['github'] = _check_github()
    if mode == 'collect':
        result['claude'] = _check_claude()
    return result


def _check_github():
    repo = config().get('repo') or REPO
    target = ['git', '-C', str(folder()), 'ls-remote', 'origin', 'HEAD'] if (folder() / '.git').is_dir() else ['git', 'ls-remote', repo, 'HEAD']
    try:
        # 비밀번호를 묻는 창이 뜨거나 멈추지 않게 한다.
        done = subprocess.run(target, capture_output=True, text=True, timeout=20,
                              env={**os.environ, 'GIT_TERMINAL_PROMPT': '0', 'GCM_INTERACTIVE': 'never'})
        ok = done.returncode == 0
    except (OSError, subprocess.SubprocessError):
        ok = False
    if ok:
        return {'ok': True, 'title': 'GitHub 연결됨', 'message': '뉴스 보관 저장소를 받을 수 있습니다.', 'commands': []}
    if not shutil.which('gh'):
        return {'ok': False, 'title': 'GitHub 로그인이 필요합니다',
                'message': '뉴스는 비공개 GitHub 저장소로 컴퓨터끼리 나눕니다. 터미널에서 GitHub CLI를 설치하고 로그인하세요.',
                'commands': ['brew install gh', 'gh auth login', 'gh auth setup-git']}
    try:
        logged = subprocess.run(['gh', 'auth', 'status'], capture_output=True, text=True, timeout=20).returncode == 0
    except (OSError, subprocess.SubprocessError):
        logged = False
    if logged:
        return {'ok': False, 'title': 'GitHub 저장소에 접근하지 못했습니다',
                'message': 'GitHub에는 로그인되어 있지만 git이 그 로그인을 쓰지 않거나, 이 계정에 저장소 권한이 없습니다.',
                'commands': ['gh auth setup-git']}
    return {'ok': False, 'title': 'GitHub 로그인이 필요합니다',
            'message': '뉴스는 비공개 GitHub 저장소로 컴퓨터끼리 나눕니다. 터미널에서 아래를 차례로 실행하고, 브라우저에서 로그인을 마치세요.',
            'commands': ['gh auth login', 'gh auth setup-git']}


def _check_claude():
    # 예약 실행이 쓸 환경(처음 등록한 환경)으로 확인해야 실제 수집과 결과가 같다.
    saved = config().get('env')
    env = saved if isinstance(saved, dict) else environment()
    prefix = ('CLAUDE_CONFIG_DIR=' + shlex.quote(env['CLAUDE_CONFIG_DIR']) + ' ') if env.get('CLAUDE_CONFIG_DIR') else ''
    claude = shutil.which('claude', path=env.get('PATH'))
    if not claude:
        return {'ok': False, 'title': 'Claude Code가 없습니다',
                'message': '매일 수집은 이 컴퓨터의 Claude Code로 뉴스를 찾습니다. 설치한 뒤 로그인하세요. 받아보기만 쓰면 필요 없습니다.',
                'commands': ['brew install --cask claude-code', prefix + 'claude auth login']}
    try:
        done = subprocess.run([claude, 'auth', 'status', '--json'], capture_output=True, text=True, timeout=20, env=env)
        logged = json.loads(done.stdout).get('loggedIn') is True
    except (OSError, ValueError, AttributeError, subprocess.SubprocessError):
        logged = False
    if logged:
        return {'ok': True, 'title': 'Claude 로그인됨', 'message': '예약 시각에 뉴스를 모을 수 있습니다.', 'commands': []}
    return {'ok': False, 'title': 'Claude 로그인이 필요합니다',
            'message': '매일 수집은 이 컴퓨터의 Claude Code로 뉴스를 찾습니다. 터미널에서 아래를 실행해 로그인하세요. 받아보기만 쓰면 필요 없습니다.',
            'commands': [prefix + 'claude auth login']}


def unload():
    subprocess.run(['launchctl', 'bootout', f'gui/{os.getuid()}/{LABEL}'], capture_output=True)


def uninstall():
    unload()
    PLIST.unlink(missing_ok=True)
    config_path().unlink(missing_ok=True)
    print('데일리뉴스 등록 해제 완료')


def ask(remote_only=False, answer=None):
    """설치 중에 한 번 묻는다. 기본은 사용 안 함: Claude 사용량을 쓰는 기능이라 모르게 켜지면 안 된다."""
    answer = answer or input
    options =[('1', 'collect', '매일 수집 — 평일 지정 시각에 Claude Code로 수집하고 공유 저장소에 올립니다')]
    if not remote_only:  # 원격 전용에는 화면이 없어 받아보기만은 의미가 없다.
        options.append(('2', 'receive', '받아보기만 — 공유 저장소에서 30분마다 받아옵니다 (Claude 사용 안 함)'))
    options.append(('3', 'off', '사용 안 함 (기본)'))
    print('데일리뉴스를 어떻게 쓸까요?\n' + '\n'.join(f'  {key}. {text}' for key, _, text in options))
    choice = answer('선택 [' + '/'.join(key for key, _, _ in options) + ', 기본 3]: ').strip() or '3'
    mode = next((m for key, m, _ in options if key == choice), None)
    if mode is None:
        raise ValueError('데일리뉴스 선택이 올바르지 않습니다.')
    at = (answer('수집 시각 [HH:MM, 기본 08:30] (두 번째 컴퓨터는 09:00 권장): ').strip() or '08:30') if mode == 'collect' else '08:30'
    install(mode, at)


def main(argv):
    command = argv[0] if argv else 'run'
    if command == 'run':
        result = run(force='--force' in argv)
        return 1 if result['result'] == 'failed' else 0
    if command == 'receive':
        return 1 if receive()['result'] == 'failed' else 0
    if command == 'install':
        rest = argv[1:]
        mode, repo = 'collect', None
        if '--mode' in rest:
            i = rest.index('--mode'); mode = rest[i + 1] if i + 1 < len(rest) else ''; del rest[i:i + 2]
        if '--repo' in rest:
            i = rest.index('--repo'); repo = rest[i + 1] if i + 1 < len(rest) else None; del rest[i:i + 2]
        try:
            install(mode, rest[0] if rest else '08:30', repo)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 1
        return 0
    if command == 'uninstall':
        uninstall()
        return 0
    if command == 'status':
        print(status_path().read_text(encoding='utf-8') if status_path().exists() else '아직 실행 기록이 없습니다.')
        return 0
    print('사용법: daily-news run [--force] | receive | install [--mode collect|receive|off] [HH:MM] [--repo URL] | uninstall | status', file=sys.stderr)
    return 2


if __name__ == '__main__':
    sys.exit(main(sys.argv[1:]))

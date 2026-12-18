"""Open the changed pages in the installed Chrome and record what it showed. Never calls a model.

Standard library only: Chrome is driven over --remote-debugging-pipe (two inherited descriptors), so no
debugging port is opened. Chrome runs inside sandbox-exec and can reach exactly one address: the port this
check serves. The internet, other local ports, the user's files and the user's Chrome profile are out of
reach, whatever the page under test tries to do.

Only what is certainly broken fails the check: the page does not load, an uncaught script error (also after
pressing a control or a key, see browser_clicks and browser_keys), or an empty screen. Everything else is written down for the test and review AI to judge.
"""
import base64
import functools
import tarfile
import http.client
import http.server
import json
import os
from pathlib import Path
import re
import select
import shutil
import signal
import socket
import subprocess
import sys
import tempfile
import threading
import time
from urllib.parse import quote, unquote, urlsplit

CHROME = ('/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',
          str(Path.home() / 'Applications/Google Chrome.app/Contents/MacOS/Google Chrome'),
          '/Applications/Chromium.app/Contents/MacOS/Chromium',
          '/Applications/Microsoft Edge.app/Contents/MacOS/Microsoft Edge')
VIEWPORTS = (('desktop', 1440, 900, False), ('mobile', 390, 844, True))
LABEL = dict(desktop='데스크톱 1440px', mobile='모바일 390px')
MAX_PAGES = 5
MAX_NOTES = 12
MAX_COPY = 300 * 1024 * 1024
CLICK_SECONDS = 120   # for pressing controls on all pages together
KEY_SECONDS = 130     # for using all pages with the keyboard together
LINK_SECONDS = 90     # for following the links of all pages together
TYPE_SECONDS = 200    # for filling in the forms of all pages together
SHOT = re.compile(r'[0-9]-(desktop|mobile|before-desktop|before-mobile|click-[0-9]|typed-[0-9])\.jpg')


class Environment(ValueError):
    """The check itself could not run. Changing the code would not help."""


def chrome():
    chosen = os.environ.get('KANBAN_CHROME')
    return next((path for path in ((chosen,) if chosen else CHROME) if os.access(path, os.X_OK)), None)


def config(value, *, internal=False):
    """Validated {'paths': [...], 'command': None | [...]}, or None when the check is off.

    Controls are pressed too unless 'clicks' is False; it is only kept when it is, so older settings stay valid.
    """
    if value is None:
        return None
    if internal and isinstance(value,dict) and 'followup' in value:
        clean=config({k:v for k,v in value.items() if k!='followup'})
        if not clean['paths'] or not clean.get('clicks',True):
            raise ValueError('추가 확인 대상이 없습니다.')
        from .browser_scenarios import TITLES
        plan = value['followup']
        if plan!='folds' and (not isinstance(plan,dict) or set(plan)!=set(clean['paths']) or
                any(not isinstance(v,list) or not v or any(not isinstance(k,str) or k not in TITLES for k in v)
                    or len(set(v))!=len(v) for v in plan.values())):
            raise ValueError('추가 확인 동작을 확인하세요.')
        return dict(clean,followup=plan)
    if not isinstance(value, dict) or set(value) - {'clicks','compare'} != {'paths', 'command'} or not isinstance(value['paths'], list) or type(value.get('clicks', True)) is not bool:
        raise ValueError('브라우저 확인 설정을 확인하세요.')
    if type(value.get('compare',False)) is not bool:
        raise ValueError('화면 비교 설정을 확인하세요.')
    paths = value['paths']
    if len(paths) > MAX_PAGES:
        raise ValueError('브라우저로 확인할 주소는 최대 %d개입니다.' % MAX_PAGES)
    for path in paths:
        if not isinstance(path, str) or not 1 <= len(path) <= 300 or not path.startswith('/') or path.startswith('//') or re.search(r'[\x00-\x20\\]', path):
            raise ValueError('주소는 /로 시작하는 경로로 입력하세요. 예: /index.html')
    command = value['command']
    if command is not None:
        from .validation_worker import arguments
        if isinstance(command, list) and command and command[0] in ('gradle', './gradlew'):
            raise ValueError('Gradle 서버는 브라우저 확인을 지원하지 않습니다.')
        command = arguments(command)
    return dict(paths=list(dict.fromkeys(paths)), command=command, **({'compare':True} if value.get('compare') else {}), **({} if value.get('clicks', True) else {'clicks': False}))


def require():
    if not chrome():
        raise ValueError('브라우저 확인에는 Google Chrome이 필요합니다. 설치하거나 브라우저 확인을 끄고 시작하세요.')


def folder(store, run_id):
    from . import collaboration
    return store.path.resolve().parent / 'browser-checks' / collaboration.identifier(run_id)


def load(store, run_id):
    """The saved report of one run; None when the check stopped before writing it."""
    try:
        return json.loads((folder(store, run_id) / 'report.json').read_text(encoding='utf-8'))
    except (OSError, ValueError):
        return None


def shot(store, run_id, name):
    if not isinstance(name, str) or not SHOT.fullmatch(name):
        raise ValueError('화면 캡처를 찾을 수 없습니다.')
    try:
        return (folder(store, run_id) / name).read_bytes()
    except OSError:
        raise ValueError('화면 캡처를 찾을 수 없습니다.') from None


def current(state):
    """The browser report of exactly the code that is verified now."""
    report = state.get('browser')
    return report if report and report.get('digest') and report['digest'] == state.get('verified_digest') else None


def images(store, run):
    """Captures to hand to a test or review AI, from the flow's report on the same code."""
    if run['role'] not in ('test', 'review') or run['tool'] not in ('claude', 'codex') or not run.get('flow_id'):
        return []
    from . import workflows
    report = current(workflows.detail(store, run['flow_id']))
    if not report:
        return []
    names = [item['screenshot'] for page in report['pages'] for item in [page] + page.get('clicks', []) if item.get('screenshot')]
    names += [shot['name'] for page in report['pages'] for form in (page.get('typing') or {}).get('forms', []) for shot in form['shots']]
    found = [folder(store, report['run_id']) / name for name in names]
    return [str(path) for path in found if path.is_file()]


def describe(report):
    """The report as the text the AI and the user's log receive."""
    if 'observations' in report:
        return 'Chrome 추가 검증 ' + json.dumps(report['observations'], ensure_ascii=False)
    if report.get('skipped'):
        return '브라우저 확인: ' + report['skipped']
    lines = ['브라우저 확인: 실제 Chrome에서 %d개 화면을 열었습니다. 외부 인터넷은 차단된 상태입니다.' % len(report['pages'])]
    for page in report['pages']:
        lines.append('- %s · %s · %s' % (page['path'], LABEL[page['viewport']], '문제 발견' if page['problems'] else '오류 없음 (참고 사항 확인)' if page['notes'] else '오류 없음'))
        if page.get('title'):
            lines.append('  제목: ' + page['title'])
        if page.get('measured'):   # Always the numbers: without them a reviewer stops to ask whether 0 or 1px is cut off.
            screen, content = page['measured']['screen'], page['measured']['content']
            lines.append('  가로 폭(잰 값): 화면 %dpx, 내용 %dpx, 넘침 %dpx' % (screen, content, content - screen))
        lines += ['  문제: ' + text for text in page['problems']]
        lines += ['  참고: ' + text for text in page['notes']]
        if page.get('screenshot'):
            lines.append('  캡처: ' + page['screenshot'])
        if 'clicks' in page:
            lines.append('  클릭: %s%s' % ('위에서 아래 순서로 %d개를 이어서 눌렀습니다.' % len(page['clicks']) if page['clicks'] else '누를 수 있는 버튼이나 탭을 찾지 못했습니다.',
                                          ' 누르지 않은 것 %d개.' % page['clicks_left'] if page.get('clicks_left') else ''))
            lines += ['    %d. %s%s → %s%s' % (number, '(새로 연 화면) ' if click['fresh'] else '', clip(click['label'], 80), click['result'], ' · 캡처: ' + click['screenshot'] if click.get('screenshot') else '')
                      for number, click in enumerate(page['clicks'], 1)]
        from . import browser_keys, browser_links, browser_typing
        if page.get('ime'):
            lines.append(browser_typing.describe_ime(page['ime']))
        lines += browser_keys.describe(page) + browser_typing.describe(page) + browser_links.describe(page)
    if report.get('server_output'):
        lines += ['서버 출력:', report['server_output'][-2000:]]
    return '\n'.join(lines) + '\n'


def context(store, state):
    report = current(state)
    if not report:
        return ''
    text = describe(report)
    if any(page.get('screenshot') for page in report['pages']):
        text += '캡처 폴더: ' + str(folder(store, report['run_id'])) + '\n'
        text += '캡처 이미지를 직접 보고 배치·글자 잘림·겹침·한글 표시를 판단하세요. 이미지를 볼 수 없다면 본 것처럼 쓰지 마세요.\n'
    text += '이 결과로 확인된 항목(화면 표시, 모바일 폭, 스크립트 오류)은 확인하지 못한 항목으로 보고하지 마세요. '
    if any(page.get('measured') for page in report['pages']):
        text += '가로 폭은 페이지를 연 직후 브라우저가 잰 값이니 가로 넘침은 이 숫자로 판단하고, 사용자에게 다시 재 달라고 하지 마세요. '
    if any(page.get('motion') for page in report['pages']):
        text += '움직임 줄이기 결과는 그 설정으로 페이지를 다시 열어 잰 것입니다. 스크립트가 직접 그리는 움직임과 조작한 뒤의 움직임은 재지 않았습니다. '
    if any((page.get('keyboard') or {}).get('stops') for page in report['pages']):
        text += '키보드 결과는 데스크톱 크기에서 실제 키 입력으로 확인한 것입니다. 초점 표시는 초점이 있을 때와 없을 때의 화면을 비교했습니다. 누른 뒤의 Tab 순서는 새로 연 화면에서 그 요소를 누른 다음 이어서 Tab을 누른 결과입니다. 적힌 키보드 동작, Tab 순서, 초점 표시는 확인하지 못한 항목으로 보고하지 말고, 목표와 맞는지 판단하세요. '
    typed = any((page.get('typing') or {}).get('forms') for page in report['pages'])
    ime = any((page.get('ime') or {}).get('status') in ('observed', 'interrupted') for page in report['pages'])
    if any(page.get('ime') for page in report['pages']):
        text += '한글 조합은 데스크톱 첫 화면의 빈 칸 한 곳에서만 시도하는 CDP 모의 시험입니다. 실제 OS 한글 자판은 확인하지 않았습니다. 화면별 실행 여부를 구분하고 확정값 불일치만으로 불합격 처리하지 마세요. '
    if typed:
        text += ('입력 결과는 페이지를 열면 보이는 칸과, 한 번 누르거나 고르거나 보낸 뒤 나타나는 칸에 실제로 글자를 적고 보낸 것입니다. 나타난 칸은 매번 새로 연 화면에서 다시 눌러 확인했습니다. 날짜와 목록은 값을 직접 골랐습니다. 무엇을 받고 막아야 하는지는 검사가 알지 못하니, 적힌 결과를 목표와 비교해 판단하세요. '
                 '적힌 입력, 경계값, 안내, 긴 글 결과는 확인하지 못한 항목으로 보고하지 마세요. 휴대폰 자판은 띄우지 않았으니 자판 종류는 적힌 type과 inputmode로 판단하세요. '
                 + ('' if ime else '한글 조합 중의 동작과 ') + '붙여넣기는 실행하지 않았습니다. 여기에 적히지 않은 칸은 적어 보지 않은 것입니다. ')
    if any((page.get('links') or {}).get('items') for page in report['pages']):
        text += '링크 결과는 실제로 눌러 옮겨 간 화면을 적은 것입니다. 적힌 이동과 돌아오기는 확인하지 못한 항목으로 보고하지 말고, 맞는 곳으로 가는지 판단하세요. '
    if any(page.get('clicks') for page in report['pages']):
        denied = any('clipboard_denied' in click for page in report['pages'] for click in page.get('clicks',[]))
        text += ('복사 권한 거부 모의 시험은 해당 버튼에만 NotAllowedError를 발생시켰습니다. 실제 OS 권한은 변경하지 않았습니다. '
                 if denied else '클립보드 권한 거부는 시험하지 않았습니다. ')
        return text + ('위 클릭은 실제 마우스 입력으로 실행한 결과입니다. 적힌 동작과 복사 내용이 목표와 맞는지 판단하고, 확인된 동작은 확인하지 못한 항목으로 보고하지 마세요. '
                       '복사는 실제 클립보드 대신 페이지 안에 기록했습니다. ' + ('' if typed or ime else '글자 입력, ') + '끌어 놓기, 휴대폰 크기에서의 클릭, 외부 서비스는 실행하지 않았습니다.\n')
    if typed or ime:
        return text + '외부 서비스는 실행하지 않았습니다.\n'
    return text + '클릭·입력 같은 조작과 외부 서비스는 이 검사에서 실행하지 않았습니다.\n'


# ---- what to open ----

def pages(workspace, base, settings):
    if settings['paths']:
        return settings['paths']
    if settings['command']:
        return ['/']

    def listed(*args):
        result = subprocess.run(['git', '-C', str(workspace), *args], capture_output=True, timeout=15)
        return [os.fsdecode(name) for name in result.stdout.split(b'\0') if name] if result.returncode == 0 else []
    html = lambda names: sorted(name for name in set(names) if name.lower().endswith(('.html', '.htm')) and (workspace / name).is_file())
    changed = listed('diff', '--name-only', '-z', '--no-renames', base, '--') if base else []
    found = html(changed + listed('ls-files', '-z', '--others', '--exclude-standard'))
    # Only styles or scripts changed: the pages at the top of the project are the ones that show it.
    found = found or html(name for name in listed('ls-files', '-z') if '/' not in name)
    return ['/' + quote(name) for name in found[:MAX_PAGES]]


class Files(http.server.SimpleHTTPRequestHandler):
    """The work copy, read-only. Nothing outside it and nothing hidden is served."""

    def send_head(self):
        root = Path(self.directory).resolve()
        target = Path(self.translate_path(self.path))
        parts = [part for part in unquote(urlsplit(self.path).path).split('/') if part]
        if any(part.startswith('.') for part in parts) or not target.resolve().is_relative_to(root):
            self.send_error(404)
            return None
        return super().send_head()

    def list_directory(self, path):
        self.send_error(404)

    def end_headers(self):
        self.send_header('Cache-Control', 'no-store')
        super().end_headers()

    def log_message(self, *_):
        pass


def quoted(path):
    return '(subpath ' + json.dumps(str(Path(path).resolve())) + ')'


def server_profile(copy, temporary, port, folders=()):
    from .validation_worker import profile
    own = '(local ip "localhost:%d")' % port
    return profile(copy, temporary, folders) + ' (allow network-bind %s) (allow network-inbound %s)' % (own, own)


def browser_profile(temporary, port, executable=None):
    own = quoted(temporary)
    executable = executable or chrome()
    return ('(version 1) (allow default) (deny network*) '
            '(allow network* (local unix-socket %s)) (allow network-outbound (remote unix-socket %s)) ' % (own, own)
            + '(allow network-outbound (remote ip "localhost:%d")) ' % port
            + '(deny file-read-data (subpath "/Users") (subpath "/Volumes") (subpath "/private/tmp") (subpath "/private/var/folders")) '
            + '(allow file-read-data %s%s) ' % (own, ' ' + quoted(Path(executable).parents[2]) if executable.startswith('/Users') else '')
            + '(deny file-write*) (allow file-write* %s (literal "/dev/null")) ' % own
            # A copy button under test must not replace what the user has on the clipboard.
            + '(deny mach-lookup (global-name "com.apple.pasteboard.1"))')


class Server:
    """Serves the pages: our own read-only file server, or the project's command on a private copy."""

    def __init__(self, workspace, settings, temporary):
        self.process = self.files = self.log = self.packages = None
        if not settings['command']:
            self.files = http.server.ThreadingHTTPServer(('127.0.0.1', 0), functools.partial(Files, directory=str(workspace)))
            self.files.daemon_threads = True
            self.port = self.files.server_address[1]
            threading.Thread(target=self.files.serve_forever, daemon=True).start()
            return
        with socket.socket() as probe:
            probe.bind(('127.0.0.1', 0))
            self.port = probe.getsockname()[1]
        # A server may write caches or a database; the verified work copy has to stay exactly as it is.
        size = 0
        for base, names, files in os.walk(workspace):
            names[:] = [name for name in names if name != '.git']
            size += sum(os.lstat(os.path.join(base, name)).st_size for name in files)
            if size > MAX_COPY:
                raise Environment('작업본이 300MB를 넘어 서버 확인용 사본을 만들 수 없습니다.')
        copy = Path(temporary) / 'app'
        shutil.copytree(workspace, copy, symlinks=True, ignore=lambda _, names: [name for name in names if name == '.git'])
        args = [part.replace('{port}', str(self.port)) for part in settings['command']]
        from . import dependencies
        project = os.environ.get(dependencies.PROJECT)
        executable, folders = dependencies.environment(args, project)
        if not executable:
            raise Environment('서버 명령을 찾지 못했습니다: ' + args[0])
        # The copy is thrown away after the check, and the packages with it.
        self.packages = dependencies.packages(project, copy)
        self.packages.__enter__()
        self.copy = copy
        self.log = open(Path(temporary) / 'server.log', 'w+b')
        env = dict(PATH=os.environ.get('PATH', '/usr/bin:/bin'), HOME=str(temporary), TMPDIR=str(temporary), LANG='en_US.UTF-8',
                   PORT=str(self.port), HOST='127.0.0.1', PYTHONDONTWRITEBYTECODE='1', PYTHONUNBUFFERED='1')
        self.process = subprocess.Popen(['/usr/bin/sandbox-exec', '-p', server_profile(copy, temporary, self.port, folders), executable, *args[1:]],
                                        cwd=copy, env=env, stdin=subprocess.DEVNULL, stdout=self.log, stderr=subprocess.STDOUT)

    def output(self):
        if not self.log:
            return ''
        size = os.fstat(self.log.fileno()).st_size
        return os.pread(self.log.fileno(), 4000, max(0, size - 4000)).decode('utf-8', 'replace').strip()

    def ready(self, seconds=30):
        """None when it answers; otherwise the reason it stopped."""
        deadline = time.monotonic() + seconds
        while self.process:
            if self.process.poll() is not None:
                return '서버 명령이 종료 코드 %d로 끝났습니다.' % self.process.returncode
            connection = http.client.HTTPConnection('127.0.0.1', self.port, timeout=2)
            try:
                connection.request('GET', '/')
                connection.getresponse()
                return None
            except (OSError, http.client.HTTPException):
                pass
            finally:
                connection.close()
            if time.monotonic() > deadline:
                raise Environment('서버가 %d초 안에 지정한 포트에서 응답하지 않았습니다. 명령에 {port}를 넣거나 PORT 환경 변수를 사용하는지 확인하세요.\n%s' % (seconds, self.output()[-1500:]))
            time.sleep(.2)
        return None

    def close(self):
        if self.files:
            self.files.shutdown()
            self.files.server_close()
        if self.process:
            end(self.process)
            self.log.close()
        if self.packages:
            self.packages.__exit__(None, None, None)


def end(process):
    if process.poll() is None:
        process.terminate()
        try:
            process.wait(timeout=3)
        except subprocess.TimeoutExpired:
            process.kill()
            process.wait()


# ---- Chrome ----

class Chrome:
    def __init__(self, temporary, port, *, executable=None):
        home = Path(temporary) / 'c'
        home.mkdir()
        self.number, self.buffer, self.events = 0, b'', []
        theirs_in, self.out = os.pipe()
        self.source, theirs_out = os.pipe()

        def descriptors():   # Chrome reads commands on 3 and writes replies to 4.
            reader, writer = os.dup(theirs_in), os.dup(theirs_out)
            os.dup2(reader, 3)
            os.dup2(writer, 4)
        args = ['/usr/bin/sandbox-exec', '-p', browser_profile(home, port, executable), executable or chrome(), '--headless=new', '--remote-debugging-pipe',
                # Chrome cannot nest its own sandbox in sandbox-exec; the profile above contains the whole browser.
                '--no-sandbox', '--user-data-dir=' + str(home / 'p'), '--no-first-run', '--no-default-browser-check', '--use-mock-keychain',
                '--disable-gpu', '--disable-background-networking', '--disable-component-update', '--disable-sync', '--disable-extensions',
                '--disable-crash-reporter', '--host-resolver-rules=MAP * ~NOTFOUND , EXCLUDE 127.0.0.1', '--lang=ko-KR', '--mute-audio', 'about:blank']
        env = dict(PATH='/usr/bin:/bin', HOME=str(home), CFFIXED_USER_HOME=str(home), TMPDIR=str(home), MAC_CHROMIUM_TMPDIR=str(home), LANG='ko_KR.UTF-8')
        self.process = subprocess.Popen(args, env=env, cwd=home, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                        preexec_fn=descriptors, close_fds=False)
        os.close(theirs_in)
        os.close(theirs_out)

    def read(self, deadline):
        """The next message, or None at the deadline."""
        while b'\0' not in self.buffer:
            left = deadline - time.monotonic()
            if left <= 0 or not select.select([self.source], [], [], left)[0]:
                return None
            chunk = os.read(self.source, 1 << 20)
            if not chunk:
                raise Environment('Chrome이 예기치 않게 종료되었습니다.')
            self.buffer += chunk
        raw, self.buffer = self.buffer.split(b'\0', 1)
        return json.loads(raw)

    def call(self, method, session=None, seconds=20, **params):
        self.number += 1
        number, message = self.number, dict(id=self.number, method=method, params=params)
        if session:
            message['sessionId'] = session
        try:
            os.write(self.out, json.dumps(message).encode() + b'\0')
        except OSError:
            raise Environment('Chrome이 예기치 않게 종료되었습니다.') from None
        deadline = time.monotonic() + seconds
        while True:
            reply = self.read(deadline)
            if reply is None:
                raise TimeoutError(method)
            if reply.get('id') == number:
                if 'error' in reply:
                    raise ValueError(reply['error'].get('message', method))
                return reply['result']
            self.keep(reply)

    def keep(self, message):
        if 'method' not in message:
            return
        self.events.append(message)
        if message['method'] == 'Page.javascriptDialogOpening':   # alert() would block the page for good
            self.number += 1
            os.write(self.out, json.dumps(dict(id=self.number, method='Page.handleJavaScriptDialog', sessionId=message['sessionId'], params=dict(accept=message['params'].get('type') == 'beforeunload'))).encode() + b'\0')

    def wait(self, method, seconds):
        deadline = time.monotonic() + seconds
        while not any(event['method'] == method for event in self.events):
            message = self.read(deadline)
            if message is None:
                return False
            self.keep(message)
        return True

    def drain(self, seconds):
        deadline = time.monotonic() + seconds
        while True:
            message = self.read(deadline)
            if message is None:
                return
            self.keep(message)

    def close(self):
        end(self.process)
        os.close(self.out)
        os.close(self.source)


MEASURE = r'''(()=>{
const root=document.documentElement,seen=e=>{const s=getComputedStyle(e),b=e.getBoundingClientRect();return s.visibility!=='hidden'&&s.display!=='none'&&b.width>0&&b.height>0;};
const width=root.clientWidth,all=document.body?[...document.body.querySelectorAll('*')].slice(0,5000):[];
const name=e=>e.tagName.toLowerCase()+(e.id?'#'+e.id:'')+(typeof e.className==='string'&&e.className.trim()?'.'+e.className.trim().split(/\s+/)[0]:'');
const overflow=root.scrollWidth-width;
const hidden=[];let left=3000;
for(const e of all){
const s=getComputedStyle(e);
if(hidden.length>=5||left<=0||/^(TEXTAREA|SELECT)$/.test(e.tagName)||e.clientWidth<20||e.clientHeight<10||!seen(e)||s.webkitLineClamp!=='none')continue;
const down=s.overflowY!=='visible'&&e.scrollHeight-e.clientHeight>=16,side=!__MOBILE__&&s.overflowX!=='visible'&&s.textOverflow!=='ellipsis'&&e.scrollWidth-e.clientWidth>=16;
if(!down&&!side)continue;
const b=e.getBoundingClientRect(),top=b.top+e.clientTop,start=b.left+e.clientLeft,walk=document.createTreeWalker(e,NodeFilter.SHOW_TEXT),range=document.createRange();
for(let n;(n=walk.nextNode())&&left-->0;){
if(!n.data.trim()||!n.parentElement.checkVisibility({checkOpacity:true,checkVisibilityCSS:true}))continue;
range.selectNodeContents(n);const r=range.getBoundingClientRect();if(!r.width||!r.height)continue;
const below=down&&r.top>=top+e.clientHeight-2,right=side&&r.left>=start+e.clientWidth-2;
if(below||right){const way=below?s.overflowY:s.overflowX;hidden.push({name:name(e),scroll:way==='auto'||way==='scroll',down:below,size:below?e.scrollHeight-e.clientHeight:e.scrollWidth-e.clientWidth,text:n.data.trim().slice(0,60)});break;}
}}
return {title:document.title.slice(0,200),text:(document.body?.innerText||'').trim().length,
visual:all.some(e=>/^(IMG|SVG|CANVAS|VIDEO|INPUT|BUTTON|TEXTAREA|SELECT|IFRAME)$/i.test(e.tagName)&&seen(e))||all.some(e=>getComputedStyle(e).backgroundImage!=='none'&&seen(e)),
hidden,screen:width,overflow,wide:overflow>1?all.filter(e=>seen(e)&&e.getBoundingClientRect().right+scrollX>width+1).slice(0,5).map(name):[],
broken:[...document.images].filter(i=>i.complete&&!i.naturalWidth&&(i.getAttribute('src')||'')).slice(0,5).map(i=>i.getAttribute('src').slice(0,200)),
viewport:!!document.querySelector('meta[name=viewport]'),height:Math.max(root.scrollHeight,document.body?.scrollHeight||0)};})()'''


def measuring(mobile):
    return MEASURE.replace('__MOBILE__', 'true' if mobile else 'false')


def hidden_text(item):
    return '%s 영역 %s에 %dpx가 가려져 캡처에 보이지 않습니다: “%s”부터. %s' % (
        '안쪽 스크롤' if item['scroll'] else '넘침을 자르는', clip(item['name'], 80), item['size'], clip(item['text'], 60),
        '더 있다는 것을 사용자가 알 수 있는지 확인하세요.' if item['scroll'] else '스크롤로도 볼 수 없으니 의도한 것인지 확인하세요.')


def clip(text, limit=400):
    text = ' '.join(str(text).split())
    return text[:limit] + ('…' if len(text) > limit else '')


def inspect(browser, origin, path, viewport, target):
    """One page at one size. Problems fail the check, notes are for the AI and the user."""
    name, width, height, mobile = viewport
    page = dict(path=path, viewport=name, width=width, title='', problems=[], notes=[], screenshot=None)
    browser.events = []
    tab = browser.call('Target.createTarget', url='about:blank')['targetId']
    session = browser.call('Target.attachToTarget', targetId=tab, flatten=True)['sessionId']
    errors, measured = [], None
    try:
        for domain in ('Page', 'Runtime', 'Network', 'Log'):
            browser.call(domain + '.enable', session)
        browser.call('Emulation.setDeviceMetricsOverride', session, width=width, height=height, deviceScaleFactor=1, mobile=mobile)
        browser.events = []
        answer = browser.call('Page.navigate', session, url=origin + path)
        if answer.get('errorText'):
            page['problems'].append('페이지를 열지 못했습니다: ' + answer['errorText'])
        elif not browser.wait('Page.loadEventFired', 15):
            page['notes'].append('15초 안에 페이지 로딩이 끝나지 않았습니다.')
        browser.drain(1)
        measured = browser.call('Runtime.evaluate', session, seconds=10, expression=measuring(mobile), returnByValue=True)['result'].get('value')
        if not page['problems']:
            size = min(4000, max(height, (measured or {}).get('height') or height))
            data = browser.call('Page.captureScreenshot', session, seconds=20, format='jpeg', quality=75, captureBeyondViewport=True,
                                clip=dict(x=0, y=0, width=width, height=size, scale=1))['data']
            target.write_bytes(base64.b64decode(data))
            page['screenshot'] = target.name
            if measured and measured['height'] > size:
                page['notes'].append('화면 길이 %dpx 중 위쪽 %dpx만 캡처했습니다.' % (measured['height'], size))
    except TimeoutError:
        # An endless loop or a frozen renderer: the page is broken for a user too.
        page['problems'].append('페이지가 응답하지 않아 확인을 마치지 못했습니다.')
    requests, external = {}, []
    document = None
    for event in browser.events:
        method, params = event['method'], event['params']
        if event.get('sessionId') != session:
            continue
        if method == 'Network.requestWillBeSent':
            url = params['request']['url']
            requests[params['requestId']] = url
            if document is None and params.get('type') == 'Document':
                document = params['requestId']
        elif method == 'Network.responseReceived' and params['response']['status'] >= 400:
            url = params['response']['url']
            if params['requestId'] == document:
                page['problems'].append('페이지가 HTTP %d로 응답했습니다.' % params['response']['status'])
            elif not url.endswith('/favicon.ico'):
                page['notes'].append('불러오지 못한 파일: %s (HTTP %d)' % (clip(url.replace(origin, ''), 200), params['response']['status']))
        elif method == 'Network.loadingFailed' and not params.get('canceled'):
            url = requests.get(params['requestId'], '')
            if url.startswith(('http:', 'https:')) and not url.startswith(origin + '/'):
                external.append(clip(url.split('?')[0], 200))
            elif url and params['requestId'] != document:
                page['notes'].append('불러오지 못한 파일: %s (%s)' % (clip(url.replace(origin, ''), 200), params.get('errorText', '')))
        elif method == 'Network.webSocketCreated' and not params['url'].startswith(origin.replace('http', 'ws', 1) + '/'):
            external.append(clip(params['url'].split('?')[0], 200))
        elif method == 'Runtime.exceptionThrown':
            detail = params['exceptionDetails']
            text = (detail.get('exception') or {}).get('description') or detail.get('text', '')
            errors.append('%s (%s:%d)' % (clip(text), clip((detail.get('url') or path).replace(origin, ''), 120), detail.get('lineNumber', 0) + 1))
        elif method == 'Runtime.consoleAPICalled' and params['type'] in ('error', 'assert'):
            page['notes'].append('콘솔 오류: ' + clip(' '.join(str(arg.get('value', arg.get('description', ''))) for arg in params['args'])))
        elif method == 'Log.entryAdded' and params['entry']['level'] == 'error' and params['entry']['source'] != 'network':
            page['notes'].append('브라우저 오류: ' + clip(params['entry']['text']))
        elif method == 'Page.javascriptDialogOpening':
            page['notes'].append('대화상자가 열려 자동으로 닫았습니다: ' + clip(params.get('message', '')))
        elif method == 'Page.frameNavigated' and not params['frame'].get('parentId'):
            landed = params['frame'].get('url', '').replace(origin, '')
            if landed != path and landed.startswith('/'):
                page['notes'].append('다른 주소로 이동했습니다: ' + clip(landed, 200))
    if measured:
        page['title'] = measured['title']
        page['measured'] = dict(screen=measured['screen'], content=measured['screen'] + measured['overflow'])
        if not measured['text'] and not measured['visual']:
            errors.append('화면이 비어 있습니다.')
        if measured['overflow'] > 1:
            page['notes'].append('가로로 %dpx 넘칩니다: %s' % (measured['overflow'], clip(', '.join(measured['wide']) or '요소 확인 필요')))
        page['notes'] += [hidden_text(item) for item in measured['hidden']]
        if measured['broken']:
            page['notes'].append('깨진 이미지: ' + clip(', '.join(measured['broken'])))
        if mobile and not measured['viewport']:
            page['notes'].append('viewport 메타 태그가 없어 휴대폰에서 축소되어 보일 수 있습니다.')
    if external:
        page['notes'].append('이 검사에서 차단된 외부 주소 (결함이 아님): ' + ', '.join(dict.fromkeys(external)))
        # A missing CDN script breaks correct pages here too, so these errors prove nothing about the code.
        page['notes'] += ['외부 주소 차단의 영향일 수 있는 오류: ' + text for text in errors]
    else:
        page['problems'] += ['처리되지 않은 스크립트 오류: ' + text if text != '화면이 비어 있습니다.' else text for text in errors]
    for key in ('problems', 'notes'):
        unique = list(dict.fromkeys(page[key]))
        page[key] = unique[:MAX_NOTES] + (['외 %d건' % (len(unique) - MAX_NOTES)] if len(unique) > MAX_NOTES else [])
    try:
        browser.call('Target.closeTarget', targetId=tab, seconds=5)
    except (TimeoutError, ValueError) as exc:
        if isinstance(exc, Environment):
            raise
    return page


def press(browser, port, report, paths, out, own_server):
    """Press the controls of every page that opened, after all captures: a press may change what a server shows."""
    from . import browser_clicks
    deadline = time.monotonic() + CLICK_SECONDS
    for index, path in enumerate(paths):
        page = next(page for page in report['pages'] if page['path'] == path and page['viewport'] == 'desktop')
        if page['problems']:
            continue
        left = deadline - time.monotonic()
        if left < 5:
            page['notes'].append('시간 제한으로 이 화면의 클릭은 확인하지 않았습니다.')
            continue
        try:
            found = browser_clicks.explore(browser, 'http://127.0.0.1:%d' % port, path, out, index, own_server, min(left, browser_clicks.SECONDS))
        except (TimeoutError, ValueError) as exc:
            if isinstance(exc, Environment):
                raise
            page['notes'].append('클릭 확인을 마치지 못했습니다: ' + clip(str(exc), 200))
            continue
        page.update(clicks=found['clicks'], clicks_left=found['left'])
        page['problems'] += found['problems']
        page['notes'] += found['notes']


def keys(browser, port, report, paths, own_server, operate):
    """Reduced motion on every page that opened, and the keyboard unless pressing controls is turned off."""
    from . import browser_keys
    origin, deadline = 'http://127.0.0.1:%d' % port, time.monotonic() + KEY_SECONDS
    for path in paths:
        page = next(page for page in report['pages'] if page['path'] == path and page['viewport'] == 'desktop')
        if page['problems']:
            continue
        for what, run in (('움직임', lambda: browser_keys.motion(browser, origin, path)),
                          ('키보드', lambda: browser_keys.explore(browser, origin, path, own_server, page.get('clicks', []), min(deadline - time.monotonic(), browser_keys.SECONDS)))):
            if what == '키보드' and not operate:
                continue
            if deadline - time.monotonic() < 10:
                page['notes'].append('시간 제한으로 이 화면의 %s 확인은 하지 않았습니다.' % what)
                continue
            try:
                found = run()
            except (TimeoutError, ValueError) as exc:
                if isinstance(exc, Environment):
                    raise
                page['notes'].append('%s 확인을 마치지 못했습니다: %s' % (what, clip(str(exc), 200)))
                continue
            if what == '움직임':
                page['motion'], notes = found
                page['notes'] += notes
            else:
                page['problems'] += found.pop('problems')
                page['notes'] += found.pop('notes')
                page['keyboard'] = found


def typing(browser, port, report, paths, out, own_server):
    """Fill in and send the forms of every page that still has no problem."""
    from . import browser_typing
    deadline = time.monotonic() + TYPE_SECONDS
    for index, path in enumerate(paths):
        page = next(page for page in report['pages'] if page['path'] == path and page['viewport'] == 'desktop')
        if page['problems']:
            continue
        left = deadline - time.monotonic()
        if left < 15:
            page['ime'] = dict(status='budget')
            page['notes'].append('시간 제한으로 이 화면의 입력은 확인하지 않았습니다.')
            continue
        try:
            found = browser_typing.explore(browser, 'http://127.0.0.1:%d' % port, path, out, index, own_server, page.get('clicks', []), min(left, browser_typing.SECONDS))
        except (TimeoutError, ValueError) as exc:
            if isinstance(exc, Environment):
                raise
            page['ime'] = dict(status='skipped')
            page['notes'].append('입력 확인을 마치지 못했습니다: ' + clip(str(exc), 200))
            continue
        page['problems'] += found.pop('problems')
        page['notes'] += found.pop('notes')
        page['typing'] = found

    # Only use time left after all ordinary forms, including those on later pages.
    for page in report['pages']:
        if page['viewport'] != 'desktop':
            continue
        if page['problems']:
            page['ime'] = dict(status='skipped')
        elif 'typing' in page:
            try:
                page['ime'] = browser_typing.ime(browser, 'http://127.0.0.1:%d%s' % (port, page['path']), deadline)
            except TimeoutError:
                page['ime'] = dict(status='timeout')
            except Exception:
                # Optional probe. CDP exceptions may contain page text.
                page['ime'] = dict(status='error')


def links(browser, port, report, paths):
    """Follow the links of every page that still has no problem."""
    from . import browser_links
    deadline = time.monotonic() + LINK_SECONDS
    for path in paths:
        page = next(page for page in report['pages'] if page['path'] == path and page['viewport'] == 'desktop')
        if page['problems']:
            continue
        left = deadline - time.monotonic()
        if left < 10:
            page['notes'].append('시간 제한으로 이 화면의 링크는 눌러 보지 않았습니다.')
            continue
        try:
            found = browser_links.explore(browser, 'http://127.0.0.1:%d' % port, path, (page.get('keyboard') or {}).get('views', []), min(left, browser_links.SECONDS))
        except (TimeoutError, ValueError) as exc:
            if isinstance(exc, Environment):
                raise
            page['notes'].append('링크 확인을 마치지 못했습니다: ' + clip(str(exc), 200))
            continue
        page['notes'] += found.pop('notes')
        page['links'] = found


def before_screens(workspace, base, settings, report, out):
    """Render the same URLs from the baseline in a separate, disposable sandbox."""
    if not base or not re.fullmatch(r'[0-9a-f]{40,64}',base):
        raise Environment('기준 커밋이 없습니다.')
    with tempfile.TemporaryDirectory(prefix='kbb-') as temporary:
        temporary = os.path.realpath(temporary)
        root = Path(temporary) / 'baseline'
        root.mkdir()
        with tempfile.TemporaryFile() as stream:
            subprocess.run(['git','-C',str(workspace),'archive','--format=tar',base],
                           stdout=stream,stderr=subprocess.PIPE,check=True,timeout=20)
            if stream.tell() > 48*1024*1024:
                raise Environment('비교할 원본이 너무 큽니다.')
            stream.seek(0)
            with tarfile.open(fileobj=stream,mode='r:') as archive:
                for entry in archive:
                    path = root / entry.name
                    if not entry.isfile() or not path.resolve().is_relative_to(root):
                        continue
                    path.parent.mkdir(parents=True,exist_ok=True)
                    with archive.extractfile(entry) as src, path.open('xb') as dst:
                        shutil.copyfileobj(src,dst)
        server = Server(root, settings, temporary)
        browser = None
        try:
            if server.ready():
                raise Environment('변경 전 서버를 시작하지 못했습니다.')
            browser = Chrome(temporary, server.port)
            origin = 'http://127.0.0.1:%d' % server.port
            for i,page in enumerate(report['pages']):
                viewport = next(v for v in VIEWPORTS if v[0] == page['viewport'])
                target = out / ('%d-before-%s.jpg' % (i//len(VIEWPORTS),viewport[0]))
                old = inspect(browser,origin,page['path'],viewport,target)
                if old['screenshot'] and not old['problems']:
                    page['before'] = target.name
                else:
                    page['before_note'] = '변경 전 화면을 확인하지 못했습니다. ' + ' '.join(old['problems'])[:200]
        finally:
            if browser:
                browser.close()
            server.close()


def check(workspace, base, settings, out):
    """Run the whole check and save report.json with the captures in `out`."""
    if not chrome():
        raise Environment('Google Chrome을 찾지 못했습니다.')
    workspace, out = Path(workspace).resolve(), Path(out)
    report = dict(passed=True, skipped=None, pages=[], server_output='')
    paths = pages(workspace, base, settings)
    if not paths:
        report['skipped'] = '변경된 HTML 파일이 없어 건너뛰었습니다.'
    else:
        out.mkdir(parents=True, exist_ok=True, mode=0o700)
        temporary = os.path.realpath(tempfile.mkdtemp(prefix='kbc-'))
        server = browser = None
        try:
            server = Server(workspace, settings, temporary)
            stopped = server.ready()
            if stopped:
                from .dependencies import missing
                reason = missing(server.output(), workspace, settings['command'], server.copy)
                if reason:
                    raise Environment(reason)
                report['pages'] = [dict(path=paths[0], viewport='desktop', width=1440, title='', problems=[stopped], notes=[], screenshot=None)]
            else:
                browser = Chrome(temporary, server.port)
                if settings.get('followup'):
                    from .browser_followup import collect
                    report['observations']=collect(browser,server.port,paths,settings['followup'])
                else:
                    for index, path in enumerate(paths):
                        for viewport in VIEWPORTS:
                            report['pages'].append(inspect(browser, 'http://127.0.0.1:%d' % server.port, path, viewport, out / ('%d-%s.jpg' % (index, viewport[0]))))
                    if settings.get('clicks', True):
                        press(browser, server.port, report, paths, out, bool(settings['command']))
                    keys(browser, server.port, report, paths, bool(settings['command']), settings.get('clicks', True))
                    if settings.get('clicks', True):
                        typing(browser, server.port, report, paths, out, bool(settings['command']))
                        links(browser, server.port, report, paths)
            report['server_output'] = server.output()
        finally:
            if browser:
                browser.close()
            if server:
                server.close()
            shutil.rmtree(temporary, ignore_errors=True)
        report['passed'] = not any(page['problems'] for page in report['pages'])
        if settings.get('compare') and any(page.get('screenshot') for page in report['pages']):
            try:
                before_screens(workspace,base,settings,report,out)
            except (OSError, ValueError, RuntimeError, subprocess.SubprocessError, tarfile.TarError, StopIteration) as exc:
                for page in report['pages']:
                    if not page.get('before'):
                        page['before_note']='변경 전 화면을 확인하지 못했습니다. '+str(exc)[:160]
    out.mkdir(parents=True, exist_ok=True, mode=0o700)
    (out / 'report.json').write_text(json.dumps(report, ensure_ascii=False), encoding='utf-8')
    return report


def emit(value):
    print(json.dumps(value, ensure_ascii=False), flush=True)


def main(settings, base, out):
    signal.signal(signal.SIGTERM, lambda number, _: sys.exit(128 + number))
    report = check(Path.cwd(), base, config(json.loads(settings),internal=True), out)
    emit({'type': 'item.completed', 'item': {'type': 'command_output', 'text': describe(report)}})
    emit({'type': 'turn.completed'} if report['passed'] else {'type': 'turn.failed', 'error': {'message': '브라우저 확인에서 문제를 찾았습니다.'}})
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    try:
        sys.exit(main(*sys.argv[1:]))
    except Exception as exc:
        emit({'type': 'turn.failed', 'error': {'code': 'validation_environment', 'message': str(exc)[:1500]}})
        sys.exit(1)

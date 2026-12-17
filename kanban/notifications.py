"""macOS notifications for what waits on the user: plans, checks, changes, failures and long finished work.

`osascript` alone shows notifications that open Script Editor when pressed. A small app built on this computer
(osacompile, ad-hoc signed, kept beside the database) shows them instead: started with a queued message it shows
it, started by pressing a notification it opens the task in the browser. Off until the user turns it on.
"""
import hashlib
import json
import os
from pathlib import Path
import plistlib
import shutil
import subprocess
import tempfile
import threading
import time
import uuid
from datetime import datetime, timedelta, timezone

from . import attachments
from .store import now

ROOT = Path(__file__).resolve().parents[1]
NAME = '나의 작업실'
IDENTIFIER = 'com.kanban.workspace.notifier'
SETTING, SEEN = 'notifications_enabled', 'notifications_seen'
LONG = 60       # seconds; shorter direct answers arrive while the user is still looking
MAX_AT_ONCE = 3

# Messages are data in files and are never compiled into the script.
SCRIPT = '''on run
	set box to %s
	set waiting to paragraphs of (do shell script "/bin/ls " & quoted form of (box & "queue") & " 2>/dev/null | /usr/bin/grep '[.]txt$' || true")
	set shown to false
	repeat with entry in waiting
		if (entry as text) is not "" then
			set source to box & "queue/" & entry
			try
				set parts to paragraphs of (read (POSIX file source) as «class utf8»)
				do shell script "/bin/rm -f " & quoted form of source
				display notification (item 3 of parts) with title (item 1 of parts) subtitle (item 2 of parts) sound name "default"
				set shown to true
				delay 1
			end try
		end if
	end repeat
	if not shown then
		try
			set address to paragraph 1 of (read (POSIX file (box & "open.txt")) as «class utf8»)
			do shell script "/bin/rm -f " & quoted form of (box & "unopened.txt")
			if address starts with "http://127.0.0.1:" then open location address
		end try
	end if
end run
'''

FLOW = {'awaiting_plan': ('계획을 확인해 주세요', '승인하면 구현을 시작합니다.'),
        'awaiting_approval': ('변경을 확인해 주세요', '검수를 마쳤습니다. 원본에는 아직 반영하지 않았습니다.'),
        'needs_model': ('이어받을 AI를 골라 주세요', '사용 한도에 도달했습니다.'),
        'needs_review': ('원본 반영 상태를 확인해 주세요', '반영이 정상으로 끝났는지 확인하지 못했습니다.'),
        'paused': ('작업이 멈췄습니다', '원인을 확인한 뒤 이어서 진행하세요.'),
        'failed': ('작업이 실패했습니다', '원인을 확인해 주세요.')}
GRAPH = {'integration_failed': ('분업 통합을 확인해 주세요', '통합이나 검증이 실패했습니다.'),
         'awaiting_apply': ('통합 변경을 확인해 주세요', '분업 결과를 원본에 반영할지 결정하세요.'),
         'needs_review': ('원본 반영 상태를 확인해 주세요', '통합 변경이 정상으로 반영됐는지 확인하지 못했습니다.'),
         'paused': ('분업이 멈췄습니다', '원인을 확인한 뒤 이어서 진행하세요.')}
STOPPED = '사용자가 중단했습니다.'


def line(text, limit):
    text = ' '.join(str(text or '').split())
    return text[:limit - 1] + '…' if len(text) > limit else text


def waiting(store):
    """{key: message} of everything that needs the user now. The key changes only when there is something new to do."""
    found = {}
    with store.connect() as db:
        boards = {row['id']: row['name'] for row in db.execute('SELECT id,name FROM boards')}
        internal = {row['id'] for row in db.execute("SELECT id FROM boards WHERE origin='internal'")}
        tasks = {row['id']: row for row in db.execute('SELECT id,board_id,title FROM collaboration_tasks WHERE archived=0')}

        def add(key, task, title, body, tab=''):
            found[key] = dict(title=title, subtitle=line(boards.get(task['board_id'], '') + ' · ' + task['title'], 90),
                              body=line(body, 160), page='task/' + task['id'] + tab)
        children = set()
        graphs = {}
        for row in db.execute('SELECT task_id,document FROM task_graphs ORDER BY updated_at'):
            graph = graphs[row['task_id']] = json.loads(row['document'])
            children.update(node.get('task_id') for node in graph.get('nodes', []))
        for task_id, graph in graphs.items():
            # A graph the user paused has no error; one that stopped by itself says why.
            if task_id in tasks and graph['status'] in GRAPH and (graph['status'] != 'paused' or graph.get('error')):
                title, body = GRAPH[graph['status']]
                add('graph:%s:%s:%s' % (graph['id'], graph['status'], graph.get('replans', 0)), tasks[task_id], title, graph.get('error') or body, '/graph')
        flows = {}
        for table, order in (('workspace_flows', 'updated_at'), ('workspace_remote_flows', 'rowid')):
            for row in db.execute('SELECT task_id,document FROM %s ORDER BY %s' % (table, order)):
                flows[row['task_id']] = json.loads(row['document'])   # the newest of a task
        for task_id, flow in flows.items():
            status = flow.get('status')
            if task_id not in tasks or status not in FLOW or flow.get('error') == STOPPED:
                continue
            if status == 'awaiting_approval' and (task_id in children or tasks[task_id]['board_id'] in internal):
                continue  # the parent task or the tool trial takes it from here
            title, body = FLOW[status]
            if status == 'paused' and flow.get('questions_pending'):
                title, body = 'AI가 질문했습니다', '답변하면 설계를 시작합니다.'
            elif status == 'paused' and flow.get('unverified_pending'):
                title, body = '직접 확인할 항목이 있습니다', 'AI가 확인하지 못한 항목 %d개의 결과를 알려 주세요.' % len(flow['unverified_pending']['result']['unverified'])
            elif status == 'paused' and flow.get('rejected_pending'):
                title, body = 'AI 지적이 남았습니다', '지적 %d건을 보고 고칠지, 이대로 진행할지 골라 주세요.' % max(1, len(flow['rejected_pending']['result']['findings']))
            elif flow.get('error'):
                body = flow['error']
            add('flow:%s:%s:%s:%d' % (flow['id'], status, flow.get('stage'), len(flow.get('attempts', []))), tasks[task_id], title, body,
                '/review' if status in ('awaiting_approval', 'needs_review') else '')
        # Direct runs and research: only what ended recently, so an old record never turns into news.
        since = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
        for row in db.execute('''SELECT id,task_id,tool,status,error,created_at,finished_at FROM workspace_runs
                WHERE flow_id IS NULL AND tool<>'validator' AND finished_at>? ''', (since,)):
            if row['task_id'] not in tasks or row['status'] not in ('succeeded', 'failed', 'interrupted'):
                continue
            if tasks[row['task_id']]['board_id'] in internal:
                continue  # Internal integration runs have no flow_id, but are not direct instructions.
            seconds = (datetime.fromisoformat(row['finished_at']) - datetime.fromisoformat(row['created_at'])).total_seconds()
            if row['status'] != 'succeeded':
                add('run:' + row['id'], tasks[row['task_id']], '직접 지시가 끝나지 못했습니다', row['error'] or '출력을 확인해 주세요.', '/chat')
            elif seconds >= LONG:
                add('run:' + row['id'], tasks[row['task_id']], 'AI 응답이 도착했습니다', '%d분 %d초 걸렸습니다.' % divmod(int(seconds), 60), '/chat')
        for row in db.execute("SELECT id,board_id,status,document FROM pm_research WHERE updated_at>? AND status IN ('succeeded','failed','interrupted')", (since,)):
            document = json.loads(row['document'])
            found['research:%s:%s:%d' % (row['id'], row['status'], len(document.get('thread') or []))] = dict(
                title='리서치가 끝났습니다' if row['status'] == 'succeeded' else '리서치가 끝나지 못했습니다',
                subtitle=line(boards.get(row['board_id'], ''), 90), body=line(attachments.plain(document.get('topic') or '') or document.get('error') or '결과를 확인해 주세요.', 160),
                page='project/' + row['board_id'] + '/pm')
    return found


class App:
    """The notification app and the folder it shares with the server."""

    def __init__(self, folder):
        self.folder = Path(folder).resolve()
        self.path = self.folder / (NAME + '.app')

    def script(self):
        return SCRIPT % json.dumps(str(self.folder) + '/', ensure_ascii=False)

    def build(self):
        version = hashlib.sha256((self.script() + IDENTIFIER + '1').encode()).hexdigest()
        mark = self.folder / 'version'
        if self.path.is_dir() and mark.is_file() and mark.read_text() == version:
            return
        (self.folder / 'queue').mkdir(parents=True, exist_ok=True, mode=0o700)
        os.chmod(self.folder, 0o700)
        with tempfile.TemporaryDirectory(dir=self.folder) as temporary:
            temporary = Path(temporary)
            (temporary / 'main.applescript').write_text(self.script(), encoding='utf-8')
            app = temporary / self.path.name
            self.run('/usr/bin/osacompile', '-o', str(app), str(temporary / 'main.applescript'))
            info = app / 'Contents' / 'Info.plist'
            values = {key: value for key, value in plistlib.loads(info.read_bytes()).items() if not key.endswith('UsageDescription')}
            values.update(CFBundleIdentifier=IDENTIFIER, CFBundleDisplayName=NAME, LSUIElement=True)
            self.icon(temporary, app, values)
            info.write_bytes(plistlib.dumps(values))
            self.run('/usr/bin/codesign', '--force', '--sign', '-', str(app))
            shutil.rmtree(self.path, ignore_errors=True)
            app.rename(self.path)
        mark.write_text(version)

    @staticmethod
    def icon(temporary, app, values):
        """The workspace icon; the default applet icon stays when it cannot be drawn."""
        try:
            subprocess.run(['/usr/bin/qlmanage', '-t', '-s', '512', '-o', str(temporary), str(ROOT / 'web' / 'favicon.svg')], capture_output=True, timeout=20, check=True)
            subprocess.run(['/usr/bin/sips', '-s', 'format', 'icns', str(temporary / 'favicon.svg.png'), '--out', str(temporary / 'icon.icns')], capture_output=True, timeout=20, check=True)
            shutil.copyfile(temporary / 'icon.icns', app / 'Contents' / 'Resources' / 'applet.icns')
        except (OSError, subprocess.SubprocessError):
            return
        (app / 'Contents' / 'Resources' / 'Assets.car').unlink(missing_ok=True)
        values.pop('CFBundleIconName', None)

    @staticmethod
    def run(*args):
        try:
            result = subprocess.run(args, capture_output=True, text=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            raise ValueError('알림 앱을 준비하지 못했습니다.') from None
        if result.returncode:
            raise ValueError('알림 앱을 준비하지 못했습니다: ' + line(result.stderr, 300))

    def save(self, path, text):
        part = path.with_name(path.name + '.part')
        part.write_text(text, encoding='utf-8')
        os.replace(part, path)

    def send(self, messages, base):
        """Show the messages. Pressing one opens its page, or the task list when several came within ten minutes."""
        self.build()
        unopened = self.folder / 'unopened.txt'
        several = len(messages) > 1 or unopened.exists() and time.time() - unopened.stat().st_mtime < 600
        self.save(self.folder / 'open.txt', base + '/#' + ('home' if several else messages[0]['page']) + '\n')
        self.save(unopened, now() + '\n')
        for message in messages:
            name = '%s-%s.txt' % (datetime.now(timezone.utc).strftime('%Y%m%d%H%M%S%f'), uuid.uuid4().hex[:8])
            self.save(self.folder / 'queue' / name, '\n'.join((message['title'], message['subtitle'] or ' ', message['body'] or ' ')) + '\n')
        self.run('/usr/bin/open', '-g', str(self.path))


class Notifier:
    def __init__(self, store, port, app=None, interval=3):
        self.store, self.port, self.interval = store, port, interval
        self.app = app or App(store.path.resolve().parent / 'notifier')
        self.lock, self.stopping = threading.Lock(), threading.Event()
        self.error = None
        self.thread = threading.Thread(target=self._loop, daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stopping.set()
        if self.thread.is_alive():
            self.thread.join(timeout=5)

    def enabled(self):
        return self.store.setting(SETTING) == '1'

    def status(self):
        return dict(available=True, enabled=self.enabled(), error=self.error)

    def configure(self, data):
        if data == {'test': True}:
            if not self.enabled():
                raise ValueError('알림을 먼저 켜세요.')
            self.sample()
        elif set(data) == {'enabled'} and type(data['enabled']) is bool:
            with self.lock:
                if data['enabled']:
                    self.app.build()
                    # What already waits is on the screen; only what comes next is news.
                    self.remember(waiting(self.store))
                self.store.set_setting(SETTING, '1' if data['enabled'] else None)
                self.error = None
            if data['enabled']:
                self.sample()
        else:
            raise ValueError('알림 설정 요청이 올바르지 않습니다.')
        return self.status()

    def sample(self):
        self.app.send([dict(title='알림이 켜졌습니다', subtitle=NAME, body='확인할 일이 생기면 이렇게 알려 드립니다.', page='home')], self.base())

    def base(self):
        return 'http://127.0.0.1:%d' % self.port

    def remember(self, found):
        self.store.set_setting(SEEN, json.dumps(sorted(found)))

    def poll(self):
        """Send what is new since the last look. The last look is stored, so a restart neither repeats nor loses one."""
        with self.lock:
            if not self.enabled():
                return []
            found = waiting(self.store)
            seen = set(json.loads(self.store.setting(SEEN) or '[]'))
            new = [found[key] for key in found if key not in seen]
            if set(found) != seen:
                self.remember(found)   # before sending: a message that cannot be shown is not retried forever
            if len(new) > MAX_AT_ONCE:
                new = [dict(title='확인할 일이 %d개 있습니다' % len(new), subtitle=NAME, body=line(', '.join(dict.fromkeys(item['title'] for item in new)), 160), page='home')]
            if new:
                self.app.send(new, self.base())
            return new

    def _loop(self):
        version = None
        with self.store.connect() as connection:
            while not self.stopping.wait(self.interval):
                try:
                    current = connection.execute('PRAGMA data_version').fetchone()[0]
                    if current == version:
                        continue
                    self.poll()
                    version, self.error = current, None
                except Exception as exc:   # a broken notification must never take the workspace down
                    version, self.error = current, line(exc, 300)

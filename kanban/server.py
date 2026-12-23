import json
import hashlib
import fcntl
import os
import signal
import sqlite3
import subprocess
import threading
import uuid
from pathlib import Path
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import urlsplit, parse_qs

from . import attachments, catalog, search, collaboration, model_catalog, executions, workspace_overview, project_manager, daily_news
from .execution_auth import Access
from .obsidian import ObsidianSync, note_key
from .store import ROOT, Store

ASSETS = {
    '/workspace-graph.js': ('workspace-graph.js', 'text/javascript'),
    '/workspace-terminal.js': ('workspace-terminal.js', 'text/javascript'),
    '/workspace-evaluations.js': ('workspace-evaluations.js', 'text/javascript'),
    '/workspace-discovery.js': ('workspace-discovery.js', 'text/javascript'),
    '/workspace-routing.js': ('workspace-routing.js', 'text/javascript'),
    '/workspace-tools.js': ('workspace-tools.js', 'text/javascript'),
    '/workspace-policies.js': ('workspace-policies.js', 'text/javascript'),
    '/workspace-pm.js': ('workspace-pm.js', 'text/javascript'),
    '/workspace-news.js': ('workspace-news.js', 'text/javascript'),'/': ('workspace.html', 'text/html'), '/kanban': ('index.html', 'text/html'),
          '/workspace.js': ('workspace.js', 'text/javascript'),
          '/workspace.css': ('workspace.css', 'text/css'),
          '/workspace-stage.js': ('workspace-stage.js', 'text/javascript'),
          '/workspace-stage.css': ('workspace-stage.css', 'text/css'),
          '/workspace-controls.js': ('workspace-controls.js', 'text/javascript'),
          '/workspace-automation.js': ('workspace-automation.js', 'text/javascript'),
          '/workspace-images.js': ('workspace-images.js', 'text/javascript'),
          '/workspace-execution.js': ('workspace-execution.js', 'text/javascript'),
          '/favicon.svg': ('favicon.svg', 'image/svg+xml'), '/app.js': ('app.js', 'text/javascript'),
          '/style.css': ('style.css', 'text/css')}


class Server(ThreadingHTTPServer):
    """The local HTTP server used by the app and by isolated test servers.

    A page load opens the document, a dozen scripts and styles and its first API calls at once,
    each on a new connection. The default listen backlog of 5 lets macOS reset some of them while
    the accept loop is busy, which shows up as a script that never loads. The loop only hands a
    connection to a thread, so a deeper backlog is enough.
    """
    request_queue_size = 128
    daemon_threads = True


REPORT_POLICY = ("sandbox allow-scripts allow-popups allow-popups-to-escape-sandbox allow-downloads allow-modals; default-src 'none'; "
                 "style-src 'unsafe-inline'; script-src 'unsafe-inline'; frame-ancestors 'none'; base-uri 'none'; form-action 'none'")


def handler(store, collector=None, obsidian=None, remote=None, models=None, runner=None, access=None, gateway=None, flows=None, graphs=None, research=None, notifier=None):
    models = models or model_catalog.Catalog(store)
    access = access or Access()
    from .execution_router import Router
    from . import workflows, policies, tool_registry, capabilities, task_routing, discovery, evaluations, task_graph, candidate_assessment, tool_trials
    router=Router(store,runner,gateway,flows)
    def policy_device(board_id):
        with store.connect() as db:board=db.execute('SELECT device_id FROM boards WHERE id=?',(board_id,)).fetchone()
        if not board:raise ValueError('프로젝트를 찾을 수 없습니다.')
        return board['device_id']

    # A persistent connection observes commits from every writer via data_version.
    # This lets unchanged polls avoid loading and serializing the entire board.
    revision_db = sqlite3.connect(store.path, check_same_thread=False)
    revision_lock = threading.Lock()
    instance = uuid.uuid4().hex

    class Handler(BaseHTTPRequestHandler):
        def respond(self, code, value, mime='application/json', page=False, unchanging=False):
            data = json.dumps(value, ensure_ascii=False).encode() if mime == 'application/json' else value
            self.send_response(code)
            self.send_header('Content-Type', mime if mime.startswith('image/') else mime + '; charset=utf-8')
            self.send_header('Content-Length', str(len(data)))
            if getattr(self, 'send_state_etag', None):
                self.send_header('ETag', self.send_state_etag)
            if getattr(self, 'execution_cookie', None):
                self.send_header('Set-Cookie', self.execution_cookie)
            self.send_header('Cache-Control', 'private, max-age=31536000, immutable' if unchanging else 'no-store')
            self.send_header('X-Content-Type-Options', 'nosniff')
            # A report page carries its own inline style and script, so it is served sandboxed: it gets an
            # opaque origin and cannot call this server's API with the browser's execution permission.
            self.send_header('Content-Security-Policy', REPORT_POLICY if page else "default-src 'self'; style-src 'self'; frame-ancestors 'none'; base-uri 'none'")
            self.end_headers()
            try:
                self.wfile.write(data)
            except (BrokenPipeError, ConnectionResetError):
                pass  # The tab closed or navigation cancelled its poll.

        def allowed(self, page=False):
            port = self.server.server_address[1]
            hosts = {f'127.0.0.1:{port}', f'localhost:{port}'}
            origin = self.headers.get('Origin')
            # Opening the static page from a link or another app is a cross-site top-level
            # navigation; it reads no data. API calls stay same-origin only.
            navigation = (page and self.headers.get('Sec-Fetch-Mode') == 'navigate'
                          and self.headers.get('Sec-Fetch-Dest') == 'document')
            return (self.headers.get('Host') in hosts
                    and (origin is None or origin in {'http://' + h for h in hosts})
                    and (navigation or self.headers.get('Sec-Fetch-Site') != 'cross-site'))

        def do_GET(self):
            path = urlsplit(self.path).path
            if not self.allowed(page=path in ('/', '/kanban')):
                return self.respond(403, {'error': 'Local access only'})
            if path in ASSETS:
                file, mime = ASSETS[path]
                return self.respond(200, (ROOT / 'web' / file).read_bytes(), mime)
            if path.startswith('/api/execution/'):
                try:
                    if path == '/api/execution/access':
                        return self.respond(200, {'authorized': access.allowed(self.headers.get('Cookie')), 'available': runner is not None})
                    query=parse_qs(urlsplit(self.path).query)
                    if path == '/api/execution/graphs':
                        return self.respond(200,{'graphs':task_graph.listing(store,query.get('task',[''])[0])})
                    if path.startswith('/api/execution/graph-proposal/'):
                        return self.respond(200,task_graph.propose(store,path.rsplit('/',1)[-1]))
                    if path.startswith('/api/execution/graph-diff/') and graphs:
                        return self.respond(200,graphs.diff(path.rsplit('/',1)[-1]))
                    if path == '/api/execution/terminals' and runner:
                        return self.respond(200,{'terminals':runner.terminals.listing(query.get('task',[''])[0])})
                    if path.startswith('/api/execution/terminal-output/') and runner:
                        if not access.allowed(self.headers.get('Cookie')): return self.respond(403,{'error':'터미널 출력은 실행 권한이 필요합니다.'})
                        return self.respond(200,runner.terminals.output(path.rsplit('/',1)[-1],int(query.get('after',['0'])[0])))
                    if path in ('/api/execution/task-report-html','/api/execution/task-questions-html'):
                        from . import task_report
                        build=task_report.page if path.endswith('report-html') else task_report.questions_page
                        return self.respond(200,build(store,query.get('id',[''])[0]).encode(),'text/html',page=True)
                    if path == '/api/execution/attachment':
                        return self.respond(200,*attachments.load(store,query.get('name',[''])[0]),unchanging=True)  # named after its content
                    if path == '/api/execution/browser-shot':
                        from .browser_check import shot
                        return self.respond(200,shot(store,query.get('run',[''])[0],query.get('name',[''])[0]),'image/jpeg')
                    if path == '/api/execution/research-html':
                        from . import research as research_records
                        record=research_records.detail(store,query.get('id',[''])[0])
                        if record['status']!='succeeded':raise ValueError('완료된 리서치만 HTML로 볼 수 있습니다.')
                        build=research_records.thread_page if query.get('part',[''])[0]=='thread' else research_records.page
                        return self.respond(200,build(store,record).encode(),'text/html',page=True)
                    if path == '/api/execution/research':
                        from . import research as research_records
                        return self.respond(200,dict(research_records.listing(store,query.get('board',[''])[0]),available=research is not None))
                    if path == '/api/execution/evaluations':
                        return self.respond(200,dict(evaluations.listing(store),options=evaluations.options(store),trials=tool_trials.listing(store),releases=tool_registry.listing(store),tasks=collaboration.listing(store)))
                    if path == '/api/execution/discovery':
                        return self.respond(200,dict(discovery.listing(store),assessments=candidate_assessment.listing(store),assessment_policies=candidate_assessment.policies(store),assessment_daily_usage=candidate_assessment.daily_usage(store)))
                    if path == '/api/execution/task-manifest':
                        return self.respond(200, {'manifest':task_routing.get(store,query.get('task',[''])[0])})
                    if path == '/api/execution/tool-overview':
                        return self.respond(200, capabilities.overview(store))
                    if path == '/api/execution/tools':
                        return self.respond(200, {'tools':tool_registry.listing(store)})
                    if path == '/api/execution/policies':
                        board_id=query.get('board',[''])[0]
                        return self.respond(200,gateway.policy_current(board_id) if policy_device(board_id) and gateway else {'policy':policies.current(store,board_id),'pending_draft':policies.pending(store,board_id)})
                    if path == '/api/execution/task-evidence':
                        from .execution_evidence import task_evidence
                        return self.respond(200, task_evidence(store, query.get('task',[''])[0]))
                    if path == '/api/execution/task-policy':
                        task_id=query.get('task',[''])[0];snapshot=policies.snapshot(store,task_id)
                        device=router.device(task_id)
                        return self.respond(200,gateway._call(device,'execution-task-policy',task_id=task_id) if not snapshot and device and gateway else {'policy':snapshot})
                    if path == '/api/execution/configuration':
                        return self.respond(200,{'parallelism':runner.capacity() if runner else 1})
                    if path == '/api/execution/remotes':
                        return self.respond(200,{'devices':gateway.devices() if gateway else []})
                    if path == '/api/execution/models' and gateway:
                        return self.respond(200,gateway.models(query.get('device',[''])[0]))
                    if path == '/api/execution/flows':
                        return self.respond(200,{'flows':router.flows(query.get('task',[''])[0])})
                    if path.startswith('/api/execution/flow-diff/') and flows:
                        return self.respond(200,router.diff(path.rsplit('/',1)[-1]))
                    if path.startswith('/api/execution/diff/'):
                        return self.respond(200,router.run_diff(path.rsplit('/',1)[-1]))
                    if path == '/api/execution/runs':
                        task_id = parse_qs(urlsplit(self.path).query).get('task', [''])[0]
                        return self.respond(200, {'runs': executions.listing(store, task_id)})
                    if path.startswith('/api/execution/output/'):
                        after = int(parse_qs(urlsplit(self.path).query).get('after', ['0'])[0])
                        return self.respond(200, executions.output(store, path.rsplit('/', 1)[-1], after))
                    return self.respond(404, {'error': 'Not found'})
                except collaboration.Conflict as exc:
                    return self.respond(409, {'error': str(exc)})
                except (ValueError, OSError) as exc:
                    return self.respond(400, {'error': str(exc)})
            if path.startswith('/api/collaboration/'):
                try:
                    if path == '/api/collaboration/models':
                        return self.respond(200, models.get())
                    if path == '/api/collaboration/projects':
                        return self.respond(200, {'projects': workspace_overview.classify(store.boards()), 'api': workspace_overview.API})
                    if path == '/api/collaboration/overview':
                        return self.respond(200, workspace_overview.overview(store, parse_qs(urlsplit(self.path).query).get('board', [''])[0]))
                    if path == '/api/collaboration/storage':
                        return self.respond(200, workspace_overview.storage(store))
                    if path == '/api/collaboration/project-settings':
                        return self.respond(200, workspace_overview.project_settings(store, parse_qs(urlsplit(self.path).query).get('board', [''])[0]))
                    if path == '/api/collaboration/integrations':
                        return self.respond(200, {'collection': collector.status() if collector else {'enabled': False, 'available': False},
                            'obsidian': obsidian.status() if obsidian else {'available': False},
                            'notifications': notifier.status() if notifier else {'available': False},
                            'remotes': remote.devices() if remote else [], 'remote_available': remote is not None, 'api': workspace_overview.API})
                    if path == '/api/collaboration/pm':
                        return self.respond(200, project_manager.board(store, parse_qs(urlsplit(self.path).query).get('board', [''])[0]))
                    if path == '/api/collaboration/defaults':
                        return self.respond(200, collaboration.defaults(store))
                    if path == '/api/collaboration/tasks':
                        query = parse_qs(urlsplit(self.path).query)
                        if query.get('archived', ['0'])[0] not in ('0', '1'):
                            raise ValueError('보관 필터가 올바르지 않습니다.')
                        return self.respond(200, workspace_overview.tasks(store,
                            query.get('archived', ['0'])[0] == '1', int(query.get('offset', ['0'])[0]),
                            query.get('board', [''])[0], query.get('status', ['all'])[0], query.get('q', [''])[0]))
                    if path.startswith('/api/collaboration/tasks/'):
                        return self.respond(200, collaboration.detail(store, path.rsplit('/', 1)[-1]))
                except (ValueError, TypeError) as exc:
                    return self.respond(400, {'error': str(exc)})
            if path == '/api/daily-news/checks':
                from . import daily_news_run
                try:
                    return self.respond(200, daily_news_run.checks(parse_qs(urlsplit(self.path).query).get('mode', ['collect'])[0]))
                except ValueError as exc:
                    return self.respond(400, {'error': str(exc)})
            if path == '/api/daily-news':
                value = parse_qs(urlsplit(self.path).query).get('date', [''])[0]
                try:
                    return self.respond(200, daily_news.day(store, value) if value else daily_news.index(store))
                except LookupError as exc:
                    return self.respond(404, {'error': str(exc)})
                except ValueError as exc:
                    return self.respond(400, {'error': str(exc)})
            if path == '/api/catalog':
                return self.respond(200, catalog.load(store))
            if path == '/api/health':
                return self.respond(200, {'ok': True, 'app': 'Kanban'})
            if path == '/api/remotes':
                return self.respond(200, {'devices': remote.devices() if remote else [], 'available': remote is not None})
            if path == '/api/remotes/machines' and remote:
                try:
                    return self.respond(200, {'machines': remote.machines()})
                except (ValueError, OSError) as exc:
                    return self.respond(400, {'error': str(exc)})
            if path == '/api/state':
                collection_status = collector.status() if collector else {'enabled': False, 'available': False}
                with revision_lock:
                    data_version = revision_db.execute('PRAGMA data_version').fetchone()[0]
                # Last-check time changes every scan but does not change the board.
                collection_revision = {key: value for key, value in collection_status.items()
                                       if key not in ('last_scan', 'files', 'roots')}
                live = (obsidian.running, obsidian.manual) if obsidian else ()
                revision = json.dumps((instance, data_version, collection_revision, live), sort_keys=True)
                etag = '"' + hashlib.sha256(revision.encode()).hexdigest() + '"'
                if self.headers.get('If-None-Match') == etag:
                    self.send_response(304)
                    self.send_header('ETag', etag)
                    self.send_header('Cache-Control', 'no-store')
                    self.end_headers()
                    return
                cards = store.cards()
                links = obsidian.links(cards) if obsidian else {}
                picks = {}
                for key, turn in (obsidian.picks() if obsidian else ()):
                    picks.setdefault(key, []).append(turn)
                for card in cards:
                    # Agent-launched sessions live inside the note of the session that started them.
                    card['obsidian'] = links.get(card.get('root_id') or card['id'])
                    card['obsidian_picks'] = picks.get(note_key(card), [])
                self.send_state_etag = etag
                return self.respond(200, {'boards': store.boards(), 'cards': cards,
                    'collection': collection_status,
                    'obsidian': obsidian.status() if obsidian else {'available': False},
                    'catalog_version': catalog.version(store)})
            if path == '/api/search':
                query = parse_qs(urlsplit(self.path).query)
                try:
                    return self.respond(200, search.run(store, query.get('q', [''])[0], query.get('target', ['all'])[0],
                                                        query.get('since', [None])[0], query.get('until', [None])[0]))
                except (ValueError, TypeError) as exc:
                    return self.respond(400, {'error': str(exc)})
            if path.startswith('/api/cards/') and path.endswith('/history'):
                try:
                    identifier = path.split('/')[3]
                    query = parse_qs(urlsplit(self.path).query)
                    if 'keys' in query:
                        return self.respond(200, store.history_keys(identifier, json.loads(query['keys'][0])))
                    before = query.get('before', [None])[0]
                    return self.respond(200, store.history(identifier, before))
                except (ValueError, TypeError) as exc:
                    return self.respond(400, {'error': str(exc)})
            self.respond(404, {'error': 'Not found'})

        def do_POST(self):
            self.mutate()

        def do_PATCH(self):
            self.mutate()

        def mutate(self):
            if not self.allowed():
                return self.respond(403, {'error': 'Local access only'})
            if self.headers.get('Content-Type', '').split(';')[0] != 'application/json':
                return self.respond(415, {'error': 'JSON required'})
            try:
                size = int(self.headers.get('Content-Length', '0'))
                if not 0 < size <= (attachments.MAX_REQUEST if self.path == '/api/execution/attachment' else 1048576):
                    raise ValueError('요청 크기가 올바르지 않습니다.')
                data = json.loads(self.rfile.read(size))
                if not isinstance(data, dict):
                    raise ValueError('JSON object required')
                path = urlsplit(self.path).path
                if self.command == 'POST' and path == '/api/execution/access':
                    if set(data) != {'token'}:
                        raise ValueError('브라우저 실행 인증 요청이 올바르지 않습니다.')
                    try:
                        self.execution_cookie = access.exchange(data['token'])
                    except PermissionError as exc:
                        return self.respond(403, {'error': str(exc)})
                    value = {'authorized': True}
                elif self.command == 'POST' and path == '/api/daily-news/schedule':
                    if set(data) - {'mode', 'at'} or not isinstance(data.get('mode'), str) or not isinstance(data.get('at', '08:30'), str):
                        raise ValueError('데일리뉴스 설정 요청이 올바르지 않습니다.')
                    from . import daily_news_run
                    # 실행기와 이 서버가 같은 기록 폴더를 보고 있을 때만 바꾼다.
                    if daily_news_run.data_dir().resolve() != store.path.resolve().parent:
                        return self.respond(409, {'error': '이 서버의 기록 폴더와 데일리뉴스 설정 위치가 다릅니다. 터미널에서 bin/daily-news install로 바꾸세요.'})
                    try:
                        daily_news_run.install(data['mode'], data.get('at', '08:30'), keep_env=True)
                    except subprocess.SubprocessError as exc:
                        raise ValueError('자동 실행 등록에 실패했습니다: ' + str(exc)[:200])
                    value = daily_news.index(store)
                elif self.command == 'POST' and path.startswith('/api/execution/'):
                    if not access.allowed(self.headers.get('Cookie')):
                        return self.respond(403, {'error': './kanban open으로 이 브라우저의 실행 권한을 연결하세요.'})
                    if not runner:
                        raise ValueError('실행 관리자가 연결되지 않았습니다.')
                    if path == '/api/execution/graph-create' and graphs:
                        value=graphs.create(data)
                    elif path == '/api/execution/graph-action' and graphs:
                        action=data.get('action')
                        if set(data)=={'id','action'} and action=='start':value=graphs.start(data['id'])
                        elif set(data)=={'id','action','autonomous'} and action=='start':value=graphs.start(data['id'],data['autonomous'])
                        elif set(data)=={'id','action'} and action in ('pause','cancel'):value=graphs.pause(data['id'],cancel=action=='cancel')
                        elif set(data)=={'id','action','result'} and action=='settle':value=graphs.settle(data['id'],data['result'])
                        elif set(data)=={'id','action','node','feedback'} and action=='reassign':value=graphs.reassign(data['id'],data['node'],data['feedback'])
                        elif set(data)=={'id','action','digest'} and action=='undo':value=graphs.undo(data['id'],data['digest'])
                        elif set(data)=={'id','action','digest'} and action=='apply':value=graphs.apply(data['id'],data['digest'])
                        else:raise ValueError('분업 동작을 확인하세요.')
                    elif path == '/api/execution/terminal-start' and set(data)=={'task_id','owner'}:
                        value=runner.terminals.start(data['task_id'],data['owner'])
                    elif path == '/api/execution/terminal-input' and set(data)=={'id','owner','text'}:
                        value=runner.terminals.input(data['id'],data['owner'],data['text'])
                    elif path == '/api/execution/terminal-claim' and set(data)=={'id','owner'}:
                        value=runner.terminals.claim(data['id'],data['owner'])
                    elif path == '/api/execution/terminal-release' and set(data)=={'id','owner'}:
                        value=runner.terminals.release(data['id'],data['owner'])
                    elif path == '/api/execution/terminal-close' and set(data)=={'id','owner'}:
                        value=runner.terminals.close(data['id'],data['owner'])
                    elif path == '/api/execution/attachment':
                        value=attachments.save(store,data)
                    elif path == '/api/execution/notifications' and notifier:
                        value=notifier.configure(data)
                    elif path == '/api/execution/research-start' and research:
                        value=research.start(data)
                    elif path == '/api/execution/research-stop' and research and set(data)=={'id'}:
                        value=research.stop_run(data['id'])
                    elif path == '/api/execution/task-report' and set(data)=={'id'}:
                        from . import task_report
                        value=task_report.save(store,data['id'])
                    elif path == '/api/execution/research-compose' and research:
                        value=research.compose(data)
                    elif path == '/api/execution/research-resume' and research:
                        value=research.resume(data)
                    elif path == '/api/execution/research-ask' and research:
                        value=research.ask(data)
                    elif path == '/api/execution/research-adopt' and research:
                        value=research.adopt(data)
                    elif path == '/api/execution/update-policy':
                        value=evaluations.configure_updates(store,data)
                    elif path == '/api/execution/evaluate':
                        value=evaluations.compare(store,data)
                    elif path == '/api/execution/tool-promote':
                        value=evaluations.promote(store,data)
                    elif path == '/api/execution/tool-rollback' and set(data)=={'name'}:
                        value=evaluations.rollback(store,data['name'])
                    elif path == '/api/execution/discovery-create':
                        value=discovery.create(store,data)
                    elif path == '/api/execution/discovery-assess':
                        value=candidate_assessment.assess(store,data)
                    elif path == '/api/execution/discovery-analysis-policy':
                        value=candidate_assessment.configure(store,data)
                    elif path == '/api/execution/discovery-stage':
                        from .candidate_artifacts import stage
                        value=stage(store,data)
                    elif path == '/api/execution/trial-prepare':
                        if not flows:raise ValueError('자동 협업 실행기가 준비되지 않았습니다.')
                        value=tool_trials.prepare(store,flows,data)
                    elif path == '/api/execution/discovery-enable' and set(data)=={'id','enabled'}:
                        value=discovery.enable(store,data['id'],data['enabled'])
                    elif path == '/api/execution/discovery-run' and set(data)=={'id'}:
                        value=discovery.run(store,data['id'],manual=True)
                    elif path == '/api/execution/routing-preview':
                        value=task_routing.preview(store,data)
                    elif path == '/api/execution/routing-configure':
                        value=task_routing.configure(store,data)
                    elif path == '/api/execution/tool-register':
                        value=tool_registry.register(store,data)
                    elif path == '/api/execution/tool-install' and set(data)=={'release_id','enabled'}:
                        value=tool_registry.install(store,data['release_id'],data['enabled'])
                    elif path == '/api/execution/tool-check' and set(data)=={'release_id','combination','action'}:
                        if data['action']=='metadata': capabilities.check_metadata(store,data['release_id'],data['combination'])
                        elif data['action']=='connection': capabilities.probe(store,data['release_id'],data['combination'])
                        elif data['action']!='status': raise ValueError('확인 동작을 선택하세요.')
                        value=capabilities.status(store,data['release_id'],data['combination'])
                    elif path == '/api/execution/policy-preview' and set(data)=={'board_id'}:
                        value=gateway.policy_preview(data['board_id']) if policy_device(data['board_id']) and gateway else policies.preview(store,data['board_id'])
                    elif path == '/api/execution/policy-discard' and set(data)=={'board_id'}:
                        value=gateway.policy_discard(data['board_id']) if policy_device(data['board_id']) and gateway else policies.discard(store,data['board_id'])
                    elif path == '/api/execution/policy-approve':
                        if 'device_id' in data and gateway:
                            device=data.pop('device_id');value=gateway._call(device,'execution-policy-approve',data=data)
                        else:value=policies.approve(store,data)
                    elif path == '/api/execution/configuration':
                        value=runner.configure(data)
                    elif path.startswith('/api/execution/remote-authorize/') and gateway and not data:
                        value=gateway.authorize(path.rsplit('/',1)[-1])
                    elif path.startswith('/api/execution/remote-revoke/') and gateway and not data:
                        value=gateway.revoke(path.rsplit('/',1)[-1])
                    elif path.startswith('/api/execution/remote-config/') and gateway:
                        value=gateway._call(path.rsplit('/',1)[-1],'execution-configure',settings=data)
                    elif path.startswith('/api/execution/remote-projects/') and gateway and not data:
                        value=gateway.refresh_projects(path.rsplit('/',1)[-1])
                    elif path.startswith('/api/execution/project-memory/') and flows:
                        from .automation import memory
                        value=memory(store,path.rsplit('/',1)[-1],data)
                    elif path.startswith('/api/execution/flows/') and flows:
                        value=router.create_flow(path.rsplit('/',1)[-1],data)
                    elif path.startswith('/api/execution/flow-action/') and flows:
                        value=router.action(path.rsplit('/',1)[-1],data)
                    elif path.startswith('/api/execution/start/'):
                        value = router.start(path.rsplit('/', 1)[-1], data)
                    elif path.startswith('/api/execution/stop/') and not data:
                        value = router.stop_run(path.rsplit('/', 1)[-1])
                    else:
                        raise ValueError('지원하지 않는 실행 요청입니다.')
                elif self.command == 'POST' and path == '/api/collaboration/models/refresh':
                    if data:
                        raise ValueError('모델 목록 갱신에는 추가 설정이 필요하지 않습니다.')
                    models.refresh(force=True)
                    value = models.snapshot()
                elif self.command == 'POST' and path == '/api/collaboration/defaults':
                    value = collaboration.save_defaults(store, data)
                elif self.command == 'POST' and path == '/api/collaboration/project-settings':
                    value = workspace_overview.save_project_settings(store, data)
                elif self.command == 'POST' and path == '/api/collaboration/pm/epics':
                    value = project_manager.create_epic(store, data)
                elif self.command == 'POST' and path.startswith('/api/collaboration/pm/epics/'):
                    value = project_manager.update_epic(store, path.rsplit('/', 1)[-1], data)
                elif self.command == 'POST' and path.startswith('/api/collaboration/pm/tasks/'):
                    value = project_manager.plan_task(store, path.rsplit('/', 1)[-1], data)
                elif self.command == 'POST' and path == '/api/collaboration/tasks':
                    value = collaboration.create(store, data)
                elif self.command == 'PATCH' and path.startswith('/api/collaboration/tasks/'):
                    value = collaboration.update(store, path.rsplit('/', 1)[-1], data)
                elif self.command == 'POST' and path == '/api/remotes' and remote:
                    action = data.get('action')
                    if action == 'probe' and set(data) == {'action', 'machine'}:
                        value = remote.probe(data['machine'])
                    elif action == 'connect' and set(data) == {'action', 'machine', 'device_id'}:
                        value = {'devices': remote.connect(data['machine'], data['device_id'])}
                    elif action == 'disconnect' and set(data) == {'action', 'device_id'}:
                        value = {'devices': remote.disconnect(data['device_id'])}
                    elif action == 'pause' and set(data) == {'action', 'device_id', 'paused'}:
                        value = {'devices': remote.pause(data['device_id'], data['paused'])}
                    else:
                        raise ValueError('원격 컴퓨터 요청이 올바르지 않습니다.')
                elif self.command == 'POST' and path == '/api/collection' and collector:
                    if set(data) == {'enabled'}:
                        store.set_collection_enabled(data['enabled'])
                    elif data != {'scan': True}:
                        raise ValueError('수집 설정이 올바르지 않습니다.')
                    collector.wake.set()
                    value = collector.status()
                elif self.command == 'POST' and path == '/api/obsidian' and obsidian:
                    if set(data) in ({'project', 'mode'}, {'project', 'mode', 'vault'}):
                        value = obsidian.configure_project(data['project'], data['mode'], data.get('vault'))
                    elif set(data) == {'card_id', 'turn_key', 'picked'}:
                        value = obsidian.pick(data['card_id'], data['turn_key'], data['picked'])
                    elif data == {'sync': True}:
                        value = obsidian.request_sync()
                    elif set(data) == {'resolve'}:
                        value = obsidian.resolve(data['resolve'])
                    else:
                        raise ValueError('Obsidian 설정 요청이 올바르지 않습니다.')
                elif self.command == 'POST' and path == '/api/descriptions':
                    if set(data) != {'kind', 'name', 'text'}:
                        raise ValueError('설명 저장 요청이 올바르지 않습니다.')
                    value = catalog.set_user_description(store, data['kind'], data['name'], data['text'])
                elif self.command == 'POST' and path == '/api/boards':
                    value = store.create_board(data.get('name'), data.get('directory'))
                elif self.command == 'PATCH' and path.startswith('/api/cards/'):
                    identifier = path.rsplit('/', 1)[-1]
                    # Cards come from collected sessions (or CLI runs); the web only archives them.
                    if set(data) == {'archived'} and isinstance(data['archived'], bool):
                        value = store.update(identifier, archived=data['archived'])
                    else:
                        raise ValueError('카드는 보관 여부만 변경할 수 있습니다.')
                else:
                    return self.respond(404, {'error': 'Not found'})
                self.respond(200, value)
            except collaboration.Conflict as exc:
                self.respond(409, {'error': str(exc)})
            except (ValueError, TypeError, OSError) as exc:
                self.respond(400, {'error': str(exc)})

        def log_message(self, fmt, *args):
            pass
    return Handler


def serve(port=31229, collect=True):
    from .installation import check
    check(mode='main')
    lock_path = Path.home() / 'Library' / 'Caches' / 'com.kanban.server.lock'
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_fd = os.open(lock_path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(lock_fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise OSError('Kanban이 이미 실행 중입니다. 기존 서버를 종료한 뒤 다시 실행하세요.')
        _serve_locked(port, collect)
    finally:
        os.close(lock_fd)


def _serve_locked(port, collect):
    from .collector import Collector
    store = Store()
    collector = Collector(store) if collect else None
    obsidian = ObsidianSync(store)
    from .remote import RemoteManager
    remote = RemoteManager(store)
    models = model_catalog.Catalog(store)
    runner = executions.Manager(store, models)
    from .workflows import Engine
    from .remote_execution import Gateway
    flows=Engine(store,runner)
    gateway=Gateway(store,remote)
    from .task_graph import Engine as GraphEngine
    graphs=GraphEngine(store,runner,flows,gateway)
    # Beside the database: a server on another database must not replace this one's permission.
    access = Access(store.path.resolve().parent / 'execution-access.json', port)
    from .research import Manager as ResearchManager
    research=ResearchManager(store,models)
    from .notifications import Notifier
    notifier=Notifier(store,port)
    server = Server(('127.0.0.1', port), handler(store, collector, obsidian, remote, models, runner, access, gateway, flows, graphs, research, notifier))
    from .discovery import Scheduler
    discovery_scheduler=Scheduler(store)
    discovery_scheduler.start()
    from .tool_trials import Monitor
    trial_monitor=Monitor(store)
    trial_monitor.start()
    graphs.start_polling()
    flows.start_polling()
    gateway.start_polling()
    notifier.start()
    models.start()
    remote.start()
    if collector:
        collector.start()
    # Separate thread: a vault failure never blocks session collection or the board.
    obsidian.start()
    print(f'Kanban → http://127.0.0.1:{port}', flush=True)

    def stop(signum, frame):
        # `kanban stop`, launchd and background launches send SIGTERM; shut down like Ctrl+C.
        raise KeyboardInterrupt
    signal.signal(signal.SIGTERM, stop)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        notifier.stop()
        discovery_scheduler.stop()
        trial_monitor.stop()
        graphs.stop()
        flows.stop()
        gateway.stop()
        research.stop()
        runner.stop()
        models.stop()
        remote.stop()
        if collector:
            collector.stop()
        obsidian.stop()
        server.server_close()

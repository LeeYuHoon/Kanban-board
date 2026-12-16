"""Read models for the workspace screens: task filters and counts, project/worktree
classification, recent activity, storage usage and per-project verification defaults.

Everything here only reads collected data, except `save_project_settings`, which stores
one settings row. Boards and collected sessions are never merged or deleted.
"""
import json
import os
import re
import time
from pathlib import Path

from . import attachments, browser_check, collaboration as c

API = 2  # Bumped when the screens need a newer server; the page shows "server update required".
ATTENTION = ('awaiting_plan', 'paused', 'needs_model', 'awaiting_approval', 'needs_review', 'failed', 'interrupted')
RUNNING = ('preparing', 'running', 'dispatching', 'waiting_capacity', 'stopping', 'applying')
PHASES = ('running', 'attention', 'done', 'ready')
TEMPORARY = ('/tmp/', '/private/tmp/', '/private/var/folders/', '/var/folders/')
# Chat scratch folders the desktop apps create per conversation; they hold sessions, not projects.
SCRATCH = re.compile(r'/Library/Application Support/Claude/scratch-workspaces/|/Documents/Codex/\d{4}-\d{2}-\d{2}/')
WORKTREE_MARKERS = ('/.claude/worktrees/', '/.worktrees/', '/.git/worktrees/')
_cache = {}


GRAPH_RUNNING = ('preparing', 'running', 'validating', 'reviewing')
GRAPH_ATTENTION = ('integration_failed', 'awaiting_apply', 'needs_review', 'paused')


def phase(item):
    """One of PHASES. 'done' means the change was applied; a finished AI answer is not 'done'.

    A task split into sub-tasks follows its graph: integration that failed or waits to be
    applied needs the user even though the parent task has no flow of its own.
    """
    state = item.get('flow_status') or item.get('run_status')
    graph = item.get('graph_status')
    if state in RUNNING or graph in GRAPH_RUNNING:
        return 'running'
    if graph == 'applied' and not item.get('flow_status'):
        return 'done'  # a later question that failed does not undo what was applied
    if state in ATTENTION or graph in GRAPH_ATTENTION:
        return 'attention'
    if item.get('flow_status') == 'applied' or graph == 'applied':
        return 'done'
    return 'ready'


def _inspect(directory):
    text = str(directory)
    path = Path(text)
    try:
        exists = path.is_dir()
    except OSError:
        exists = False
    if exists:
        marker = path / '.git'
        try:
            if marker.is_file():
                line = marker.read_text(errors='ignore').strip()
                if line.startswith('gitdir:'):
                    git_dir = Path(line[7:].strip())
                    if not git_dir.is_absolute():
                        git_dir = Path(os.path.normpath(path / git_dir))
                    if git_dir.parent.name == 'worktrees':
                        return 'worktree', str(git_dir.parent.parent.parent), True
        except OSError:
            pass
    for marker in WORKTREE_MARKERS:
        if marker in text + '/':
            return 'worktree', text.split(marker)[0], exists
    if re.search(r'/workspaces/[0-9a-f]{32}/?$', text):
        return 'worktree', None, exists
    match = re.match(r'^(.*/orca/workspaces/[^/]+)/[^/]+/?$', text) or re.match(r'^(.+)-worktrees/[^/]+/?$', text)
    if match:
        return 'worktree', match.group(1), exists
    if any((text + '/').startswith(prefix) for prefix in TEMPORARY) or SCRATCH.search(text + '/'):
        return 'temporary', None, exists
    return 'project', None, exists


def classify(boards):
    """Adds kind ('project' | 'worktree' | 'temporary'), exists, root_directory, parent_id and group.

    A board the user registered is always a project. Remote folders cannot be inspected from
    this computer, so only their path shape is used and `exists` stays None.
    """
    stamp = time.monotonic()
    by_directory = {b['directory']: b for b in boards if not b.get('device_id')}
    result = []
    for board in boards:
        item = dict(board)
        directory = board['directory']
        if board.get('device_id'):
            kind, root, exists = 'worktree' if board.get('origin') == 'internal' else 'project', None, None
            for marker in WORKTREE_MARKERS:
                if marker in directory + '/':
                    kind, root = 'worktree', directory.split(marker)[0]
        else:
            cached = _cache.get(directory)
            if not cached or stamp - cached[0] > 60:
                cached = _cache[directory] = (stamp, _inspect(directory))
            kind, root, exists = cached[1]
        if board.get('origin') == 'manual':
            kind, root = 'project', None
        parent = by_directory.get(root) if root else None
        inferred = False
        if root and not parent and '/orca/workspaces/' in root + '/':
            # Orca keeps worktrees outside the repository. Link by folder name only when exactly one
            # local project has that name, and say that the link is inferred.
            named = [b for b in boards if not b.get('device_id') and Path(b['directory']).name == Path(root).name
                     and b['id'] != board['id'] and (b.get('origin') == 'manual'
                                                 or (_cache.get(b['directory']) or (0, _inspect(b['directory'])))[1][0] == 'project')]
            if len(named) == 1:
                parent, inferred = named[0], True
        item.update(kind=kind, exists=exists, root_directory=root,
                    parent_id=parent['id'] if parent and parent['id'] != board['id'] else None, parent_inferred=inferred,
                    group=(parent['name'] if parent else Path(root).name) if root else None)
        result.append(item)
    return result


def _enriched(db, archived, board=''):
    internal = {row['id'] for row in db.execute("SELECT id FROM boards WHERE origin='internal'")}
    items = [c.decode(row) for row in db.execute('''SELECT id,board_id,title,goal,roles,status,archived,
        revision,created_at,updated_at FROM collaboration_tasks WHERE archived=? AND (?='' OR board_id=?)
        ORDER BY created_at DESC,id DESC''', (int(archived), board, board))]
    for item in items:
        goal = item.pop('goal')
        item['summary'] = ' '.join(attachments.plain(goal).split())[:160]
        c.attach_status(db, item)
        graph = db.execute('SELECT document,updated_at FROM task_graphs WHERE task_id=? ORDER BY updated_at DESC LIMIT 1', (item['id'],)).fetchone()
        item['graph_status'] = json.loads(graph['document']).get('status') if graph else None
        if item['graph_status'] == 'cancelled' or item['graph_status'] == 'applied' and c.changed_since(db, item['id'], graph['updated_at']):
            item['graph_status'] = None
        item['phase'] = phase(item)
        # A sub-task or trial whose own work is finished is applied, checked or given up by its parent.
        if item['board_id'] in internal and item['phase'] != 'running' and item.get('flow_status') in (None, 'awaiting_approval'):
            item['phase'] = 'done'
    return items


def tasks(store, archived=False, offset=0, board='', status='all', query=''):
    """Filtered page of tasks plus counts for the whole (board, query) scope."""
    if type(offset) is not int or not 0 <= offset <= 1000000:
        raise ValueError('목록 위치가 올바르지 않습니다.')
    if status not in ('all', *PHASES):
        raise ValueError('상태 필터가 올바르지 않습니다.')
    if not isinstance(board, str) or len(board) > 128 or not isinstance(query, str) or len(query) > 200:
        raise ValueError('목록 필터가 올바르지 않습니다.')
    needle = query.strip().lower()
    with store.connect() as db:
        names = {row['id']: row['name'] for row in db.execute('SELECT id,name FROM boards')}
        scope = [item for item in _enriched(db, archived)
                 if (not board or item['board_id'] == board)
                 and (not needle or needle in (item['title'] + ' ' + names.get(item['board_id'], '')).lower())]
    counts = {name: sum(1 for item in scope if item['phase'] == name) for name in PHASES}
    counts['all'] = len(scope)
    matched = scope if status == 'all' else [item for item in scope if item['phase'] == status]
    page = matched[offset:offset + 50]
    return {'tasks': page, 'total': len(matched), 'counts': counts, 'api': API,
            'next_offset': offset + len(page) if offset + len(page) < len(matched) else None}


def overview(store, board=''):
    """What needs the user and what happened recently, from stored runs, flows and task events."""
    if not isinstance(board, str) or len(board) > 128:
        raise ValueError('프로젝트 필터가 올바르지 않습니다.')
    with store.connect() as db:
        scope = _enriched(db, False, board)
        finished = [item['board_id'] for item in _enriched(db, True, board) if item['phase'] == 'done']
        titles = {item['id']: item for item in scope}
        activity = []
        if titles:
            marks = ','.join('?' * len(titles))
            ids = tuple(titles)
            for row in db.execute(f'''SELECT task_id,kind,created_at FROM collaboration_events
                    WHERE task_id IN ({marks}) ORDER BY seq DESC LIMIT 12''', ids):
                activity.append(dict(task_id=row['task_id'], kind='task', detail=row['kind'], at=row['created_at']))
            for row in db.execute(f'''SELECT task_id,role,tool,status,created_at,finished_at FROM workspace_runs
                    WHERE task_id IN ({marks}) ORDER BY COALESCE(finished_at,created_at) DESC LIMIT 12''', ids):
                activity.append(dict(task_id=row['task_id'], kind='run', detail=row['status'], role=row['role'],
                                     tool=row['tool'], at=row['finished_at'] or row['created_at']))
            for row in db.execute(f'''SELECT task_id,status,updated_at FROM workspace_flows
                    WHERE task_id IN ({marks}) ORDER BY updated_at DESC LIMIT 12''', ids):
                activity.append(dict(task_id=row['task_id'], kind='flow', detail=row['status'], at=row['updated_at']))
            # Remote flows are cached documents without an indexed time; a missing time is left out, not invented.
            for row in db.execute(f"""SELECT task_id,document FROM workspace_remote_flows
                    WHERE task_id IN ({marks}) ORDER BY rowid DESC LIMIT 12""", ids):
                document = json.loads(row['document'])
                stamp = document.get('updated_at') or document.get('created_at')
                if isinstance(stamp, str) and stamp:
                    activity.append(dict(task_id=row['task_id'], kind='flow', detail=document.get('status'), at=stamp, remote=True))
            for row in db.execute(f"""SELECT task_id,document,updated_at FROM task_graphs
                    WHERE task_id IN ({marks}) ORDER BY updated_at DESC LIMIT 12""", ids):
                activity.append(dict(task_id=row['task_id'], kind='graph', detail=json.loads(row['document']).get('status'), at=row['updated_at']))
    activity.sort(key=lambda entry: entry['at'], reverse=True)
    for entry in activity:
        entry['title'] = titles[entry['task_id']]['title']
        entry['board_id'] = titles[entry['task_id']]['board_id']
    per_board = {}
    for item in scope:
        bucket = per_board.setdefault(item['board_id'], dict.fromkeys(('all', *PHASES), 0))
        bucket['all'] += 1
        bucket[item['phase']] += 1
    # Finished work that was archived: still part of what a project has done, as on its PM board.
    for board_id in finished:
        bucket = per_board.setdefault(board_id, dict.fromkeys(('all', *PHASES), 0))
        bucket['archived_done'] = bucket.get('archived_done', 0) + 1
    return {'attention': [item for item in scope if item['phase'] == 'attention'][:20],
            'activity': activity[:10], 'boards': per_board, 'api': API}


def _size(path, deadline):
    total, complete = 0, True
    stack = [path]
    while stack:
        if time.monotonic() > deadline:
            return total, False
        try:
            with os.scandir(stack.pop()) as entries:
                for entry in entries:
                    try:
                        if entry.is_dir(follow_symlinks=False):
                            stack.append(entry.path)
                        else:
                            total += entry.stat(follow_symlinks=False).st_size
                    except OSError:
                        complete = False
        except OSError:
            complete = False
    return total, complete


def storage(store, budget=2.0):
    """Disk use of the task workspaces next to the database. Nothing is removed here."""
    root = store.path.resolve().parent / 'workspaces'
    deadline = time.monotonic() + budget
    with store.connect() as db:
        runs = {}
        for row in db.execute('''SELECT r.id,r.workspace_key,r.task_id,r.status,r.flow_id,t.title,t.board_id
                FROM workspace_runs r JOIN collaboration_tasks t ON t.id=r.task_id ORDER BY r.created_at'''):
            runs.setdefault(row['workspace_key'] or row['id'], []).append(dict(row))
        flows = {row['id']: row['status'] for row in db.execute('SELECT id,status FROM workspace_flows')}
    items = []
    try:
        names = sorted(entry.name for entry in os.scandir(root) if entry.is_dir(follow_symlinks=False))
    except OSError:
        names = []
    for name in names:
        size, complete = _size(str(root / name), deadline)
        linked = runs.get(name, [])
        if not linked:
            state = 'unlinked'
        elif any(run['status'] in ('preparing', 'running', 'stopping') for run in linked):
            state = 'running'
        else:
            statuses = {flows.get(run['flow_id']) for run in linked if run['flow_id']}
            state = ('applied' if statuses and statuses <= {'applied'} else
                     'closed' if statuses and statuses <= {'applied', 'cancelled', 'failed'} else 'unapplied')
        items.append(dict(name=name, bytes=size, complete=complete, state=state,
                          protected=state in ('running', 'unapplied', 'unlinked'),
                          task_id=linked[-1]['task_id'] if linked else None,
                          title=linked[-1]['title'] if linked else None,
                          board_id=linked[-1]['board_id'] if linked else None))
    database = 0
    for suffix in ('', '-wal', '-shm'):
        try:
            database += os.stat(str(store.path) + suffix).st_size
        except OSError:
            pass
    return {'workspaces': items, 'workspace_bytes': sum(item['bytes'] for item in items),
            'database_bytes': database, 'complete': all(item['complete'] for item in items),
            'directory': str(root), 'cleanup_supported': False, 'api': API}


def project_settings(store, board_id):
    store.board(board_id)
    saved = store.setting('project_validation:' + board_id)
    browser = store.setting('project_browser:' + board_id)
    return {'board_id': board_id, 'validation': json.loads(saved) if saved else None,
            'browser': json.loads(browser) if browser else None, 'browser_available': browser_check.chrome() is not None}


def save_project_settings(store, data):
    if set(data) - {'browser'} != {'board_id', 'validation'}:
        raise ValueError('프로젝트 검증 기준 요청이 올바르지 않습니다.')
    store.board(data['board_id'])
    validation = data['validation']
    if validation is not None:
        from .validation_worker import arguments
        arguments(validation)
    if 'browser' in data:
        browser = browser_check.config(data['browser'])
        store.set_setting('project_browser:' + data['board_id'], None if browser is None else json.dumps(browser, ensure_ascii=False))
    store.set_setting('project_validation:' + data['board_id'],
                      None if validation is None else json.dumps(validation, ensure_ascii=False))
    return project_settings(store, data['board_id'])

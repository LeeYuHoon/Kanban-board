"""Workspace read models: task filters and counts, project/worktree classification,
activity, storage and per-project verification defaults, including the HTTP surface."""
import copy
import json
import sqlite3
import subprocess
import tempfile
import threading
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from http.client import HTTPConnection
from pathlib import Path
from urllib.parse import quote

from kanban import capabilities, collaboration as c, tool_registry, workspace_overview as w
from kanban.server import Server, handler
from kanban.store import Store, now


class Base(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name).resolve()
        self.store = Store(self.root / 'state' / 'test.sqlite3')
        (self.root / 'app').mkdir()
        (self.root / 'notes').mkdir()
        self.board = self.store.create_board('앱', str(self.root / 'app'))
        self.other = self.store.create_board('노트', str(self.root / 'notes'))
        w._cache.clear()

    def task(self, title='작업', board=None, archived=False):
        item = c.create(self.store, dict(id=uuid.uuid4().hex, board_id=(board or self.board)['id'], title=title,
                                         goal=title + ' 목표\n둘째 줄', roles=copy.deepcopy(c.DEFAULT_ROLES)))
        if archived:
            item = c.update(self.store, item['id'], dict(revision=item['revision'], archived=True))
        return item

    def run_row(self, task, status, flow_id=None, created=None, workspace_key=''):
        identifier = uuid.uuid4().hex
        with self.store.connect() as db:
            db.execute('''INSERT INTO workspace_runs (id,task_id,role,tool,model,effort,goal,project,mode,status,created_at,
                finished_at,request_payload,flow_id,workspace_key) VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)''',
                       (identifier, task['id'], 'code', 'codex', '', 'medium', 'g', str(self.root / 'app'), 'worktree', status,
                        created or now(), None if status in ('preparing', 'running', 'stopping') else now(), '{}', flow_id,
                        workspace_key))
        return identifier

    def flow_row(self, task, status, stage='code'):
        identifier = uuid.uuid4().hex
        document = dict(id=identifier, task_id=task['id'], status=status, stage=stage)
        with self.store.connect() as db:
            db.execute('INSERT INTO workspace_flows VALUES (?,?,?,?,?,?)',
                       (identifier, task['id'], status, json.dumps(document), '{}', now()))
        return identifier

    def session_board(self, name, directory, device=None):
        identifier = uuid.uuid4().hex
        with self.store.connect() as db:
            if device:
                db.execute("INSERT OR IGNORE INTO remote_devices (id,alias,machine,token,enabled) VALUES (?,?,?,?,1)",
                           (device, 'studio', 'studio', 'token'))
                db.execute("INSERT INTO boards (id,name,directory,created_at,origin,device_id,remote_directory) VALUES (?,?,?,?,'session',?,?)",
                           (identifier, name, 'remote:' + device + ':' + directory, now(), device, directory))
            else:
                db.execute("INSERT INTO boards (id,name,directory,created_at,origin) VALUES (?,?,?,?,'session')",
                           (identifier, name, directory, now()))
        return identifier


class PhaseAndFilterTests(Base):
    def test_phase_separates_ai_answer_from_applied_change(self):
        ready, answered, running, waiting, failed, applied, cancelled = (self.task(str(i)) for i in range(7))
        self.run_row(answered, 'succeeded')
        self.run_row(running, 'running')
        self.run_row(waiting, 'succeeded', self.flow_row(waiting, 'awaiting_plan', 'plan'))
        self.run_row(failed, 'failed')
        self.run_row(applied, 'succeeded', self.flow_row(applied, 'applied', 'review'))
        self.flow_row(cancelled, 'cancelled')
        phases = {item['id']: item['phase'] for item in w.tasks(self.store)['tasks']}
        self.assertEqual(phases[ready['id']], 'ready')
        self.assertEqual(phases[answered['id']], 'ready', 'a finished AI answer is not finished development work')
        self.assertEqual(phases[running['id']], 'running')
        self.assertEqual(phases[waiting['id']], 'attention')
        self.assertEqual(phases[failed['id']], 'attention')
        self.assertEqual(phases[applied['id']], 'done')
        self.assertEqual(phases[cancelled['id']], 'ready')

    def test_every_engine_status_maps_to_one_phase(self):
        from kanban import workflows
        for status in (*workflows.LOCKED, 'applied', 'cancelled', 'failed', 'dispatching'):
            self.assertIn(w.phase({'flow_status': status, 'run_status': None}), w.PHASES, status)
        for status in workflows.LOCKED:
            self.assertIn(w.phase({'flow_status': status}), ('running', 'attention'), status + ' must not look idle')
        self.assertFalse(set(w.ATTENTION) & set(w.RUNNING))

    def test_newer_direct_run_replaces_a_finished_flow(self):
        task = self.task()
        self.run_row(task, 'succeeded', self.flow_row(task, 'applied'), created='2020-01-01T00:00:00+00:00')
        self.assertEqual(w.tasks(self.store)['tasks'][0]['phase'], 'done')
        self.run_row(task, 'running')
        item = w.tasks(self.store)['tasks'][0]
        self.assertEqual((item['phase'], item['flow_status'], item['flow_stage']), ('running', None, None))

    def test_token_usage_survives_an_answer_stored_in_several_rows(self):
        from kanban import evaluations, executions
        task = self.task()
        run = self.run_row(task, 'succeeded')
        event = dict(type='result', result='긴 답변 ' * 8000, usage=dict(input_tokens=10, output_tokens=20, cache_creation_input_tokens=30, cache_read_input_tokens=40))
        executions.append(self.store, run, 'stdout', json.dumps(dict(type='system')) + '\n')
        executions.append(self.store, run, 'stdout', 'not json\n' + json.dumps(event, ensure_ascii=False) + '\n')
        self.assertEqual(evaluations.usage(self.store, [('code', dict(id=run, tool='claude'))]), 100)
        self.assertEqual([e['type'] for e in executions.events(self.store, run)], ['system', 'result'])
        silent = self.run_row(task, 'succeeded')
        self.assertIsNone(evaluations.usage(self.store, [('code', dict(id=run, tool='claude')), ('review', dict(id=silent, tool='codex'))]))

    def test_archived_finished_work_is_counted_for_its_project(self):
        done, dropped, left = self.task('끝냄'), self.task('그만둠'), self.task('남음')
        self.flow_row(done, 'applied')
        for task in (done, dropped):
            c.update(self.store, task['id'], dict(revision=task['revision'], archived=True))
        for scope in ('', self.board['id']):
            counts = w.overview(self.store, scope)['boards']
            self.assertEqual(counts, {self.board['id']: dict(all=1, running=0, attention=0, done=0, ready=1, archived_done=1)})

    def direct(self, task, status, edits, created=None):
        run = self.run_row(task, status, created=created)
        with self.store.connect() as db:
            db.execute('UPDATE workspace_runs SET mode=? WHERE id=?', ('worktree' if edits else 'read-only', run))

    def test_a_question_after_applying_keeps_the_task_applied(self):
        task = self.task()
        self.run_row(task, 'succeeded', self.flow_row(task, 'applied'), created='2020-01-01T00:00:00+00:00')
        state = lambda: (lambda item: (item['phase'], item['flow_status']))(w.tasks(self.store)['tasks'][0])
        for status in ('succeeded', 'failed', 'stopped', 'interrupted'):
            self.direct(task, status, edits=False)
            self.assertEqual(state(), ('done', 'applied'), status)
        self.direct(task, 'succeeded', edits=True)
        self.assertEqual(state(), ('ready', None))
        self.direct(task, 'succeeded', edits=False)   # the edit is still not in the original
        self.assertEqual(state(), ('ready', None))

    def test_an_edit_before_the_flow_does_not_count_as_newer(self):
        task = self.task()
        self.direct(task, 'succeeded', edits=True, created='2019-01-01T00:00:00+00:00')
        self.run_row(task, 'succeeded', self.flow_row(task, 'applied'), created='2020-01-01T00:00:00+00:00')
        self.direct(task, 'succeeded', edits=False)
        self.assertEqual(w.tasks(self.store)['tasks'][0]['phase'], 'done')

    def test_a_question_after_an_applied_graph_keeps_it_applied(self):
        task = self.task()
        with self.store.connect() as db:
            db.execute('INSERT INTO task_graphs VALUES (?,?,?,?)', ('g', task['id'], json.dumps(dict(id='g', status='applied', nodes=[])), now()))
        state = lambda: (lambda item: (item['phase'], item['graph_status']))(w.tasks(self.store)['tasks'][0])
        self.direct(task, 'failed', edits=False)
        self.assertEqual(state(), ('done', 'applied'))
        self.direct(task, 'running', edits=False)
        self.assertEqual(state()[0], 'running')
        self.direct(task, 'succeeded', edits=True)
        self.assertEqual(state(), ('ready', None))

    def test_counts_cover_the_scope_and_filters_page_within_it(self):
        mine = [self.task('로그인 ' + str(i)) for i in range(3)]
        theirs = self.task('검색', self.other)
        self.task('보관한 작업', archived=True)
        self.run_row(mine[0], 'running')
        self.flow_row(mine[1], 'awaiting_approval', 'review')
        result = w.tasks(self.store)
        self.assertEqual(result['counts'], dict(running=1, attention=1, done=0, ready=2, all=4))
        self.assertEqual(result['total'], 4)
        scoped = w.tasks(self.store, board=self.board['id'], status='attention')
        self.assertEqual([t['id'] for t in scoped['tasks']], [mine[1]['id']])
        self.assertEqual(scoped['counts']['all'], 3, 'counts describe the project, not the status filter')
        self.assertEqual(scoped['total'], 1)
        self.assertEqual([t['id'] for t in w.tasks(self.store, query='노트')['tasks']], [theirs['id']],
                         'the project name is searchable')
        self.assertEqual(w.tasks(self.store, query='  로그인 2 ')['total'], 1)
        self.assertEqual(w.tasks(self.store, archived=True)['counts']['all'], 1)
        self.assertEqual(w.tasks(self.store, board='missing')['tasks'], [])

    def test_pagination_keeps_filter_and_is_stable(self):
        for index in range(60):
            self.task('작업 %02d' % index, self.board if index % 2 else self.other)
        first = w.tasks(self.store, board=self.board['id'])
        self.assertEqual((len(first['tasks']), first['total'], first['next_offset']), (30, 30, None))
        page = w.tasks(self.store)
        rest = w.tasks(self.store, offset=page['next_offset'])
        self.assertEqual((len(page['tasks']), page['next_offset'], len(rest['tasks']), rest['next_offset']), (50, 50, 10, None))
        self.assertFalse({t['id'] for t in page['tasks']} & {t['id'] for t in rest['tasks']})
        self.assertEqual(w.tasks(self.store, offset=1000)['tasks'], [])

    def test_listing_keeps_the_fields_older_callers_read(self):
        task = self.task()
        old = c.listing(self.store)
        new = w.tasks(self.store)
        self.assertEqual(set(old), {'tasks', 'total', 'next_offset'})
        for key in ('id', 'board_id', 'title', 'roles', 'status', 'archived', 'revision', 'created_at', 'updated_at',
                    'run_status', 'flow_status'):
            self.assertEqual(new['tasks'][0][key], old['tasks'][0][key], key)
        self.assertEqual(new['tasks'][0]['summary'], '작업 목표 둘째 줄')
        self.assertNotIn('goal', new['tasks'][0])
        self.assertEqual(new['tasks'][0]['id'], task['id'])

    def test_invalid_filters_are_rejected(self):
        for arguments in (dict(offset=-1), dict(offset='0'), dict(status='finished'), dict(board=None),
                          dict(board='x' * 129), dict(query='x' * 201), dict(query=3)):
            with self.assertRaises(ValueError, msg=str(arguments)):
                w.tasks(self.store, **arguments)
        with self.assertRaises(ValueError):
            w.overview(self.store, board=5)


class GraphAndRemoteTests(Base):
    def graph_row(self, task, status):
        with self.store.connect() as db:
            db.execute('INSERT INTO task_graphs VALUES (?,?,?,?)',
                       (uuid.uuid4().hex, task['id'], json.dumps(dict(status=status, nodes=[])), now()))

    def test_split_task_follows_its_graph(self):
        expected = dict(ready='ready', running='running', validating='running', integration_failed='attention',
                        awaiting_apply='attention', needs_review='attention', paused='attention', applied='done',
                        cancelled='ready')
        tasks = {status: self.task(status) for status in expected}
        for status, task in tasks.items():
            self.graph_row(task, status)
        listed = {t['id']: t for t in w.tasks(self.store)['tasks']}
        for status, task in tasks.items():
            self.assertEqual(listed[task['id']]['phase'], expected[status], status)
        self.assertIsNone(listed[tasks['cancelled']['id']]['graph_status'])
        self.assertEqual(w.tasks(self.store)['counts'], dict(running=2, attention=4, done=1, ready=2, all=9))
        self.assertIn(('graph', 'awaiting_apply'), {(a['kind'], a['detail']) for a in w.overview(self.store)['activity']})

    def test_running_flow_outranks_a_finished_graph(self):
        task = self.task()
        self.graph_row(task, 'applied')
        self.run_row(task, 'running')
        self.assertEqual(w.tasks(self.store)['tasks'][0]['phase'], 'running')

    def test_remote_flow_state_and_activity_come_from_the_cached_document(self):
        device = uuid.uuid4().hex
        remote_board = {'id': self.session_board('원격 앱', '/Users/remote/app', device)}
        task = self.task('원격 작업', remote_board)
        silent = self.task('시각 없는 원격 작업', remote_board)
        with self.store.connect() as db:
            for item, document in ((task, dict(status='awaiting_plan', stage='plan', updated_at='2030-01-01T00:00:00+00:00')),
                                   (silent, dict(status='running', stage='code'))):
                identifier = uuid.uuid4().hex
                db.execute('INSERT INTO workspace_remote_flows (id,task_id,device_id,document,request_payload,status) VALUES (?,?,?,?,?,?)',
                           (identifier, item['id'], device, json.dumps(dict(document, id=identifier)), '{}', document['status']))
        listed = {t['id']: t for t in w.tasks(self.store, board=remote_board['id'])['tasks']}
        self.assertEqual((listed[task['id']]['phase'], listed[task['id']]['flow_stage']), ('attention', 'plan'))
        self.assertEqual(listed[silent['id']]['phase'], 'running')
        activity = w.overview(self.store, remote_board['id'])['activity']
        self.assertEqual(activity[0], dict(task_id=task['id'], kind='flow', detail='awaiting_plan', at='2030-01-01T00:00:00+00:00',
                                           remote=True, title='원격 작업', board_id=remote_board['id']))
        self.assertFalse([a for a in activity if a['task_id'] == silent['id'] and a['kind'] == 'flow'],
                         'a remote flow without a time is not given a made-up one')


class OverviewTests(Base):
    def test_attention_activity_and_board_counts_come_from_stored_state(self):
        waiting, quiet, elsewhere = self.task('계획 대기'), self.task('조용한 작업'), self.task('다른 프로젝트', self.other)
        flow = self.flow_row(waiting, 'awaiting_plan', 'plan')
        self.run_row(waiting, 'succeeded', flow)
        self.run_row(elsewhere, 'running')
        result = w.overview(self.store)
        self.assertEqual([t['id'] for t in result['attention']], [waiting['id']])
        self.assertEqual(result['boards'][self.board['id']], dict(all=2, running=0, attention=1, done=0, ready=1))
        self.assertEqual(result['boards'][self.other['id']]['running'], 1)
        kinds = {(a['kind'], a['detail']) for a in result['activity']}
        self.assertTrue({('task', 'created'), ('run', 'succeeded'), ('run', 'running'), ('flow', 'awaiting_plan')} <= kinds)
        self.assertEqual(result['activity'], sorted(result['activity'], key=lambda a: a['at'], reverse=True))
        self.assertTrue(all(a['title'] and a['board_id'] for a in result['activity']))
        scoped = w.overview(self.store, self.other['id'])
        self.assertEqual(scoped['attention'], [])
        self.assertEqual({a['task_id'] for a in scoped['activity']}, {elsewhere['id']})
        self.assertEqual(set(scoped['boards']), {self.other['id']})

    def test_archived_tasks_and_empty_store_are_quiet(self):
        archived = self.task('끝난 작업', archived=True)
        self.assertEqual(w.overview(self.store), dict(attention=[], activity=[], boards={}, api=w.API))
        self.assertEqual(w.tasks(self.store, archived=True)['tasks'][0]['id'], archived['id'])


class ClassificationTests(Base):
    def git(self, folder, *args):
        subprocess.run(['git', *args], cwd=folder, check=True, capture_output=True)

    def test_registered_projects_worktrees_and_scratch_folders(self):
        app = self.root / 'app'
        self.git(app, 'init', '-q')
        self.git(app, '-c', 'user.name=t', '-c', 'user.email=t@example.invalid', 'commit', '-q', '--allow-empty', '-m', 'init')
        linked = self.root / 'app-feature'
        self.git(app, 'worktree', 'add', '-q', str(linked), '-b', 'feature')
        ids = dict(linked=self.session_board('feature', str(linked)),
                   removed=self.session_board('gone', str(app / '.claude' / 'worktrees' / 'gone')),
                   run=self.session_board('run', str(self.root / 'state' / 'workspaces' / ('a' * 32))),
                   orca=self.session_board('orca', '/Users/someone/orca/workspaces/app/task-1'),
                   scratch=self.session_board('scratch', '/private/tmp/scratch-xyz'),
                   plain=self.session_board('plain', '/Users/nobody-for-tests/projects/plain'))
        result = {b['id']: b for b in w.classify(self.store.boards())}
        self.assertEqual((result[self.board['id']]['kind'], result[self.board['id']]['exists']), ('project', True))
        linked_board = result[ids['linked']]
        self.assertEqual((linked_board['kind'], linked_board['parent_id'], linked_board['group'], linked_board['exists']),
                         ('worktree', self.board['id'], '앱', True))
        self.assertEqual(Path(linked_board['root_directory']).resolve(), app)
        removed = result[ids['removed']]
        self.assertEqual((removed['kind'], removed['parent_id'], removed['exists']), ('worktree', self.board['id'], False))
        self.assertEqual((result[ids['run']]['kind'], result[ids['run']]['parent_id']), ('worktree', None))
        self.assertEqual((result[ids['orca']]['kind'], result[ids['orca']]['group'], result[ids['orca']]['parent_inferred']),
                         ('worktree', '앱', True))
        self.assertEqual(result[ids['scratch']]['kind'], 'temporary')
        self.assertEqual((result[ids['plain']]['kind'], result[ids['plain']]['exists']), ('project', False))

    def test_relative_gitdir_pointer_resolves_to_the_repository(self):
        app = self.root / 'app'
        (app / '.git' / 'worktrees' / 'rel').mkdir(parents=True)
        linked = self.root / 'rel-tree'
        linked.mkdir()
        (linked / '.git').write_text('gitdir: ../app/.git/worktrees/rel\n')
        submodule = self.root / 'notes' / 'module'
        submodule.mkdir()
        (submodule / '.git').write_text('gitdir: ../.git/modules/module\n')
        ids = (self.session_board('rel', str(linked)), self.session_board('module', str(submodule)))
        result = {b['id']: b for b in w.classify(self.store.boards())}
        self.assertEqual((result[ids[0]]['kind'], result[ids[0]]['root_directory'], result[ids[0]]['parent_id']),
                         ('worktree', str(app), self.board['id']))
        self.assertNotEqual(result[ids[1]]['kind'], 'worktree', 'a submodule is not a worktree of its parent')

    def test_scratch_folders_sibling_worktrees_and_inferred_orca_parent(self):
        ids = dict(claude=self.session_board('scratch-1', '/Users/x/Library/Application Support/Claude/scratch-workspaces/a/b/scratch-1'),
                   codex=self.session_board('new-chat', '/Users/x/Documents/Codex/2026-07-15/new-chat'),
                   sibling=self.session_board('token-usage', str(self.root / 'app-worktrees' / 'token-usage')),
                   orca=self.session_board('task-1', '/Users/x/orca/workspaces/app/task-1'),
                   unknown=self.session_board('task-2', '/Users/x/orca/workspaces/elsewhere/task-2'))
        result = {b['id']: b for b in w.classify(self.store.boards())}
        self.assertEqual((result[ids['claude']]['kind'], result[ids['codex']]['kind']), ('temporary', 'temporary'))
        self.assertEqual((result[ids['sibling']]['kind'], result[ids['sibling']]['parent_id'], result[ids['sibling']]['parent_inferred']),
                         ('worktree', self.board['id'], False))
        self.assertEqual((result[ids['orca']]['kind'], result[ids['orca']]['parent_id'], result[ids['orca']]['parent_inferred'],
                          result[ids['orca']]['group']), ('worktree', self.board['id'], True, '앱'))
        self.assertEqual((result[ids['unknown']]['parent_id'], result[ids['unknown']]['parent_inferred'], result[ids['unknown']]['group']),
                         (None, False, 'elsewhere'))
        (self.root / 'again').mkdir()
        (self.root / 'again' / 'app').mkdir()
        self.store.create_board('같은 이름', str(self.root / 'again' / 'app'))
        w._cache.clear()
        ambiguous = {b['id']: b for b in w.classify(self.store.boards())}[ids['orca']]
        self.assertEqual((ambiguous['parent_id'], ambiguous['parent_inferred']), (None, False), 'two candidates: no guess')

    def test_registered_board_stays_a_project_even_inside_a_worktree_path(self):
        folder = self.root / 'app' / '.claude' / 'worktrees' / 'mine'
        folder.mkdir(parents=True)
        mine = self.store.create_board('직접 등록', str(folder))
        result = {b['id']: b for b in w.classify(self.store.boards())}[mine['id']]
        self.assertEqual((result['kind'], result['parent_id'], result['root_directory']), ('project', None, None))

    def test_remote_boards_are_not_inspected_on_this_computer(self):
        device = uuid.uuid4().hex
        project = self.session_board('원격 앱', str(self.root / 'app'), device)
        worktree = self.session_board('원격 작업본', '/Users/remote/app/.claude/worktrees/x', device)
        result = {b['id']: b for b in w.classify(self.store.boards())}
        self.assertEqual((result[project]['kind'], result[project]['exists'], result[project]['parent_id']), ('project', None, None),
                         'a remote path that happens to exist locally must not be treated as local')
        self.assertEqual((result[worktree]['kind'], result[worktree]['exists'], result[worktree]['parent_id']),
                         ('worktree', None, None))
        self.assertEqual(result[project]['directory'], str(self.root / 'app'))

    def test_classification_never_changes_collected_boards(self):
        self.session_board('gone', str(self.root / 'app' / '.claude' / 'worktrees' / 'gone'))
        before = self.store.boards()
        w.classify(before)
        w.classify(self.store.boards())
        self.assertEqual(self.store.boards(), before)
        self.assertFalse((self.root / 'app' / '.claude').exists())


class ProjectSettingsTests(Base):
    def test_round_trip_clear_and_isolation_between_projects(self):
        self.assertEqual(w.project_settings(self.store, self.board['id']), {**dict(board_id=self.board['id'], validation=None, browser=None), 'browser_available': w.browser_check.chrome() is not None})
        saved = w.save_project_settings(self.store, dict(board_id=self.board['id'], validation=['pytest', '-q']))
        self.assertEqual(saved['validation'], ['pytest', '-q'])
        self.assertEqual(w.project_settings(Store(self.store.path), self.board['id'])['validation'], ['pytest', '-q'])
        self.assertIsNone(w.project_settings(self.store, self.other['id'])['validation'])
        self.assertIsNone(w.save_project_settings(self.store, dict(board_id=self.board['id'], validation=None))['validation'])

    def test_rejects_unknown_projects_and_unsafe_commands(self):
        for data in (dict(board_id='missing', validation=['pytest']), dict(board_id=self.board['id']),
                     dict(board_id=self.board['id'], validation=['pytest'], extra=1),
                     dict(board_id=self.board['id'], validation='pytest'), dict(board_id=self.board['id'], validation=[]),
                     dict(board_id=self.board['id'], validation=['pytest', 3]), dict(board_id=None, validation=['pytest'])):
            with self.assertRaises(ValueError, msg=str(data)):
                w.save_project_settings(self.store, data)
        with self.assertRaises(ValueError):
            w.project_settings(self.store, 'missing')
        self.assertIsNone(w.project_settings(self.store, self.board['id'])['validation'], 'a rejected save stores nothing')

    def test_same_rules_as_starting_a_flow(self):
        from kanban.validation_worker import arguments
        for value in (['python3', '-m', 'unittest'], ['./gradlew', 'test', '--offline']):
            arguments(value)
            self.assertEqual(w.save_project_settings(self.store, dict(board_id=self.board['id'], validation=value))['validation'], value)

    def test_concurrent_saves_leave_one_complete_value(self):
        values = [['pytest', '-k', str(index)] for index in range(12)]
        with ThreadPoolExecutor(6) as pool:
            list(pool.map(lambda v: w.save_project_settings(self.store, dict(board_id=self.board['id'], validation=v)), values))
        self.assertIn(w.project_settings(self.store, self.board['id'])['validation'], values)
        with self.store.connect() as db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM settings WHERE key LIKE 'project_validation:%'").fetchone()[0], 1)

    def test_remote_project_settings_stay_on_main_under_the_board_id(self):
        remote = self.session_board('원격 앱', '/Users/remote/app', uuid.uuid4().hex)
        w.save_project_settings(self.store, dict(board_id=remote, validation=['npm', 'test']))
        self.assertEqual(w.project_settings(self.store, remote)['validation'], ['npm', 'test'])
        self.assertIsNone(w.project_settings(self.store, self.board['id'])['validation'])


class StorageTests(Base):
    def test_sizes_states_and_protection_without_deleting_anything(self):
        root = self.store.path.parent / 'workspaces'
        running, unapplied, applied, closed = (self.task(str(i)) for i in range(4))
        layout = dict(running=(running, 'running', None), unapplied=(unapplied, 'succeeded', 'awaiting_approval'),
                      applied=(applied, 'succeeded', 'applied'), closed=(closed, 'stopped', 'cancelled'))
        for name, (task, status, flow_status) in layout.items():
            (root / name).mkdir(parents=True)
            (root / name / 'file.txt').write_bytes(b'x' * 1000)
            self.run_row(task, status, self.flow_row(task, flow_status) if flow_status else None, workspace_key=name)
        (root / 'orphan' / 'deep').mkdir(parents=True)
        (root / 'orphan' / 'deep' / 'file.bin').write_bytes(b'y' * 2500)
        (root / 'note.txt').write_text('not a workspace')
        result = w.storage(self.store)
        items = {item['name']: item for item in result['workspaces']}
        self.assertEqual({name: (item['state'], item['protected']) for name, item in items.items()},
                         dict(running=('running', True), unapplied=('unapplied', True), applied=('applied', False),
                              closed=('closed', False), orphan=('unlinked', True)))
        self.assertEqual(items['orphan']['bytes'], 2500)
        self.assertEqual(result['workspace_bytes'], 6500)
        self.assertEqual(items['applied']['task_id'], applied['id'])
        self.assertIsNone(items['orphan']['task_id'])
        self.assertGreater(result['database_bytes'], 0)
        self.assertTrue(result['complete'])
        self.assertIs(result['cleanup_supported'], False)
        self.assertTrue(all((root / name).is_dir() for name in items), 'reading storage must not remove workspaces')

    def test_direct_run_workspace_without_a_flow_is_protected(self):
        task = self.task()
        (self.store.path.parent / 'workspaces' / 'direct').mkdir(parents=True)
        self.run_row(task, 'succeeded', workspace_key='direct')
        item = w.storage(self.store)['workspaces'][0]
        self.assertEqual((item['state'], item['protected']), ('unapplied', True))

    def test_missing_directory_and_time_budget(self):
        self.assertEqual(w.storage(self.store)['workspaces'], [])
        root = self.store.path.parent / 'workspaces' / 'big'
        root.mkdir(parents=True)
        (root / 'a').write_bytes(b'z' * 10)
        result = w.storage(self.store, budget=-1)
        self.assertFalse(result['complete'], 'an unfinished size must be reported as incomplete, not as zero')
        self.assertFalse(result['workspaces'][0]['complete'])


class ToolOverviewTests(Base):
    def test_latest_check_per_stage_expiry_and_host_versions(self):
        original = capabilities.host_version
        self.addCleanup(setattr, capabilities, 'host_version', original)
        self.addCleanup(capabilities._versions.clear)
        capabilities._versions.clear()
        capabilities.host_version = lambda host: {'codex': '9.9'}.get(host)
        skill = self.root / 'skill'
        skill.mkdir()
        (skill / 'SKILL.md').write_text('check')
        release = tool_registry.register(self.store, dict(directory=str(skill), metadata=dict(
            name='reviewer', version='1.0', kind='skill', source='test', license='MIT', hosts=['codex'],
            capabilities=['review'], permissions=['project.read'], dependencies=[], entrypoint=[])))
        fresh = capabilities.overview(self.store)
        self.assertEqual(fresh['hosts'], dict(claude=None, codex='9.9', ollama=None))
        tool = fresh['tools'][0]
        self.assertFalse(tool['enabled'])
        self.assertEqual({stage: check['status'] for stage, check in tool['checks'].items()},
                         dict(metadata='unverified', connection='unverified', task='unverified'))
        combo = dict(host='codex', host_version='9.9', model='default', device='main', auth='configured', permissions=['project.read'])
        capabilities.record(self.store, release['id'], combo, 'metadata', 'passed', 'ok')
        capabilities.record(self.store, release['id'], combo, 'connection', 'failed', 'old result')
        capabilities.record(self.store, release['id'], dict(combo, model='other'), 'connection', 'passed', 'newer result')
        capabilities.record(self.store, release['id'], combo, 'task', 'passed', 'short lived', ttl=1)
        with self.store.connect() as db:
            db.execute("UPDATE tool_checks SET expires_at=1 WHERE stage='task'")
        tool_registry.install(self.store, release['id'], True)
        tool = capabilities.overview(self.store)['tools'][0]
        self.assertTrue(tool['enabled'])
        self.assertEqual((tool['checks']['metadata']['status'], tool['checks']['connection']['status'],
                          tool['checks']['connection']['evidence'], tool['checks']['connection']['combination']['model'],
                          tool['checks']['task']['status']), ('passed', 'passed', 'newer result', 'other', 'expired'))
        self.assertEqual(tool['ready_combinations'], [], 'passed stages of different combinations must not add up')
        by_model = {item['combination']['model']: item for item in tool['combinations']}
        self.assertEqual({stage: check['status'] for stage, check in by_model['default']['checks'].items()},
                         dict(metadata='passed', connection='failed', task='expired'))
        self.assertEqual({stage: check['status'] for stage, check in by_model['other']['checks'].items()},
                         dict(metadata='unverified', connection='passed', task='unverified'))
        self.assertFalse(by_model['default']['ready'] or by_model['other']['ready'])
        for stage in ('metadata', 'task'):
            capabilities.record(self.store, release['id'], dict(combo, model='other'), stage, 'passed', 'complete')
        stale = dict(combo, host_version='1.0')
        missing_auth = dict(combo, model='third', auth='missing')
        for stage in ('metadata', 'connection', 'task'):
            capabilities.record(self.store, release['id'], stale, stage, 'passed', 'old host')
            capabilities.record(self.store, release['id'], missing_auth, stage, 'passed', 'ignored by record')
        tool = capabilities.overview(self.store)['tools'][0]
        self.assertEqual([combination['model'] for combination in tool['ready_combinations']], ['other'])
        flags = {(item['combination']['model'], item['combination']['host_version']): (item['ready'], item['current'])
                 for item in tool['combinations']}
        self.assertEqual(flags[('other', '9.9')], (True, True))
        self.assertEqual(flags[('default', '1.0')], (True, False), 'verified against a host version that is no longer installed')
        self.assertEqual(flags[('third', '9.9')][0], False, 'checks recorded without authentication stay unverified')
        self.assertEqual(tool['checks']['task']['status'], 'unverified',
                         'the summary is only the newest record of any combination; readiness comes from ready_combinations')
        from kanban import preparation_tools
        roles = {role: dict(tool='codex', model='other', effort='medium') for role in c.ROLES}
        task = c.create(self.store, dict(id=uuid.uuid4().hex, board_id=self.board['id'], title='t', goal='g', roles=roles))
        usable = preparation_tools.inventory(self.store, task['id'], roles)
        self.assertEqual({candidate['combination']['model'] for candidate in usable}, {'other'},
                         'ready_combinations agrees with what automatic selection accepts')


class HttpTests(Base):
    def setUp(self):
        super().setUp()
        self.server = Server(('127.0.0.1', 0), handler(self.store))
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.addCleanup(self.thread.join)
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.port = self.server.server_address[1]

    def request(self, method, path, body=None, headers=None):
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        self.addCleanup(connection.close)
        send = {'Host': '127.0.0.1:%d' % self.port, **(headers or {})}
        if body is not None:
            send['Content-Type'] = 'application/json'
        connection.request(method, path, None if body is None else json.dumps(body), send)
        response = connection.getresponse()
        return response.status, json.loads(response.read())

    def test_task_listing_filters_and_errors_over_http(self):
        first, second = self.task('로그인'), self.task('검색', self.other)
        self.flow_row(first, 'awaiting_plan', 'plan')
        status, body = self.request('GET', '/api/collaboration/tasks?archived=0&board=%s&status=attention&q=%s'
                                    % (self.board['id'], quote('로그인')))
        self.assertEqual((status, [t['id'] for t in body['tasks']], body['counts']['attention'], body['api']),
                         (200, [first['id']], 1, w.API))
        status, body = self.request('GET', '/api/collaboration/tasks')
        self.assertEqual((status, body['total'], {t['id'] for t in body['tasks']}), (200, 2, {first['id'], second['id']}))
        for query in ('status=nope', 'offset=-3', 'offset=abc', 'archived=2', 'q=' + 'x' * 201):
            status, body = self.request('GET', '/api/collaboration/tasks?' + query)
            self.assertEqual(status, 400, query)
            self.assertIn('error', body)

    def test_projects_overview_storage_integrations_and_settings_over_http(self):
        task = self.task()
        self.flow_row(task, 'awaiting_approval', 'review')
        status, body = self.request('GET', '/api/collaboration/projects')
        self.assertEqual((status, body['api'], {p['kind'] for p in body['projects']}), (200, w.API, {'project'}))
        self.assertTrue(all({'id', 'name', 'directory', 'origin', 'created_at'} <= set(p) for p in body['projects']))
        status, body = self.request('GET', '/api/collaboration/overview?board=' + self.board['id'])
        self.assertEqual((status, [t['id'] for t in body['attention']]), (200, [task['id']]))
        self.assertEqual(self.request('GET', '/api/collaboration/overview?board=' + 'x' * 200)[0], 400)
        status, body = self.request('GET', '/api/collaboration/storage')
        self.assertEqual((status, body['workspaces'], body['cleanup_supported']), (200, [], False))
        status, body = self.request('GET', '/api/collaboration/integrations')
        self.assertEqual(status, 200)
        self.assertEqual((body['collection']['available'], body['obsidian']['available'], body['remotes'], body['remote_available']),
                         (False, False, [], False), 'a server without collector/Obsidian/remote must say unavailable')
        path = '/api/collaboration/project-settings'
        self.assertEqual(self.request('GET', path + '?board=' + self.board['id']), (200, dict(board_id=self.board['id'], validation=None, browser=None, browser_available=w.browser_check.chrome() is not None)))
        self.assertEqual(self.request('POST', path, dict(board_id=self.board['id'], validation=['pytest'])),
                         (200, dict(board_id=self.board['id'], validation=['pytest'], browser=None, browser_available=w.browser_check.chrome() is not None)))
        self.assertEqual(self.request('GET', path + '?board=' + self.board['id'])[1]['validation'], ['pytest'])
        for bad in (dict(board_id='missing', validation=['pytest']), dict(board_id=self.board['id'], validation='pytest'),
                    dict(board_id=self.board['id'])):
            self.assertEqual(self.request('POST', path, bad)[0], 400, str(bad))
        self.assertEqual(self.request('GET', path + '?board=missing')[0], 400)
        self.assertEqual(self.request('GET', path)[0], 400)

    def test_new_endpoints_keep_the_local_only_rule(self):
        for path in ('/api/collaboration/overview', '/api/collaboration/storage', '/api/collaboration/integrations',
                     '/api/collaboration/project-settings?board=' + self.board['id'], '/api/execution/tool-overview'):
            self.assertEqual(self.request('GET', path, headers={'Host': 'evil.example'})[0], 403, path)
            self.assertEqual(self.request('GET', path, headers={'Origin': 'http://evil.example'})[0], 403, path)
        status, _ = self.request('POST', '/api/collaboration/project-settings', dict(board_id=self.board['id'], validation=['pytest']),
                                 headers={'Origin': 'http://evil.example'})
        self.assertEqual(status, 403)
        self.assertIsNone(w.project_settings(self.store, self.board['id'])['validation'])

    def test_page_load_burst_of_connections_is_not_reset(self):
        """A page opens its document, scripts, styles and first API calls together; none may be reset."""
        import socket
        self.assertGreaterEqual(Server.request_queue_size, 64)
        failures, paths = [], ['/', '/workspace.js', '/workspace.css', '/workspace-stage.js', '/api/collaboration/projects',
                               '/api/collaboration/tasks?archived=0', '/api/collaboration/overview', '/favicon.svg']

        def fetch(path, start):
            start.wait()
            try:
                with socket.create_connection(('127.0.0.1', self.port), timeout=10) as connection:
                    connection.sendall(('GET %s HTTP/1.0\r\nHost: 127.0.0.1:%d\r\n\r\n' % (path, self.port)).encode())
                    data = b''
                    while True:
                        chunk = connection.recv(65536)
                        if not chunk:
                            break
                        data += chunk
                if not data.startswith(b'HTTP/1.0 200'):
                    failures.append((path, data[:40]))
            except OSError as exc:
                failures.append((path, repr(exc)))

        for _ in range(3):
            start = threading.Event()
            workers = [threading.Thread(target=fetch, args=(paths[index % len(paths)], start)) for index in range(96)]
            for worker in workers:
                worker.start()
            start.set()
            for worker in workers:
                worker.join()
        self.assertEqual(failures, [])

    def test_tool_overview_is_readable_without_execution_access(self):
        status, body = self.request('GET', '/api/execution/tool-overview')
        self.assertEqual((status, body['tools'], set(body['hosts'])), (200, [], {'claude', 'codex', 'ollama'}))


class ExistingDataTests(unittest.TestCase):
    def test_database_created_before_these_screens_still_lists(self):
        with tempfile.TemporaryDirectory() as temp:
            path = Path(temp) / 'old.sqlite3'
            store = Store(path)
            board = store.create_board('p', temp)
            task = c.create(store, dict(id=uuid.uuid4().hex, board_id=board['id'], title='예전 작업', goal='g',
                                        roles=copy.deepcopy(c.DEFAULT_ROLES)))
            with sqlite3.connect(path) as db:  # a flow document written before `stage` and friends were read here
                db.execute('INSERT INTO workspace_flows VALUES (?,?,?,?,?,?)',
                           ('f' * 32, task['id'], 'awaiting_plan', json.dumps({'id': 'f' * 32, 'status': 'awaiting_plan'}), '{}', now()))
                db.execute("DELETE FROM settings WHERE key LIKE 'project_validation:%'")
            item = w.tasks(Store(path))['tasks'][0]
            self.assertEqual((item['phase'], item['flow_stage']), ('attention', None))
            self.assertIsNone(w.project_settings(Store(path), board['id'])['validation'])
            self.assertEqual(c.listing(Store(path))['tasks'][0]['flow_status'], 'awaiting_plan')


if __name__ == '__main__':
    unittest.main()

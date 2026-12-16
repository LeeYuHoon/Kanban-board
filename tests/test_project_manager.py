"""PM layer: epics, task priority and prerequisites, the derived board, the plan context
given to the planning AI, and the HTTP surface."""
import copy
import json
import os
import tempfile
import threading
import time
import unittest
import uuid
from datetime import datetime, timedelta, timezone
from http.client import HTTPConnection
from pathlib import Path
from unittest import mock

from kanban import collaboration as c, project_manager as pm, workflows, workspace_overview as w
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

    def task(self, title, board=None):
        return c.create(self.store, dict(id=uuid.uuid4().hex, board_id=(board or self.board)['id'], title=title,
                                         goal=title + ' 목표', roles=copy.deepcopy(c.DEFAULT_ROLES)))

    def flow(self, task, status, stage='plan', updated=None, **extra):
        identifier = uuid.uuid4().hex
        document = dict(id=identifier, task_id=task['id'], status=status, stage=stage, **extra)
        with self.store.connect() as db:
            db.execute('INSERT INTO workspace_flows VALUES (?,?,?,?,?,?)',
                       (identifier, task['id'], status, json.dumps(document, ensure_ascii=False), '{}', updated or now()))
        return identifier

    def epic(self, title='결제', board=None):
        return pm.create_epic(self.store, dict(id=uuid.uuid4().hex, board_id=(board or self.board)['id'], title=title,
                                              objective=title + ' 기능을 출시한다'))

    def plan(self, task, epic=None, priority=2, depends=(), reason='', revision=None):
        current = self.item(task)['plan_revision'] if revision is None else revision
        return pm.plan_task(self.store, task['id'], dict(revision=current, epic_id=epic['id'] if epic else None,
                                                         priority=priority, depends_on=[d['id'] for d in depends], reason=reason))

    def view(self, board=None):
        return pm.board(self.store, (board or self.board)['id'])

    def item(self, task):
        return next(t for t in self.view()['tasks'] if t['id'] == task['id'])


class EpicTests(Base):
    def test_create_is_idempotent_and_rejects_a_different_payload(self):
        data = dict(id=uuid.uuid4().hex, board_id=self.board['id'], title='결제', objective='결제를 출시한다')
        first = pm.create_epic(self.store, data)
        self.assertEqual(pm.create_epic(self.store, data), first)
        self.assertEqual((first['revision'], first['closed']), (1, False))
        with self.assertRaises(c.Conflict):
            pm.create_epic(self.store, dict(data, title='다른 이름'))
        self.assertEqual(len(self.view()['epics']), 1)

    def test_create_validates_fields_and_project(self):
        good = dict(id=uuid.uuid4().hex, board_id=self.board['id'], title='결제', objective='목표')
        for bad in (dict(good, title=''), dict(good, objective=' '), dict(good, board_id='없는-프로젝트'),
                    dict(good, id='x'), {k: v for k, v in good.items() if k != 'objective'}, dict(good, extra=1)):
            with self.assertRaises(ValueError):
                pm.create_epic(self.store, bad)
        self.assertEqual(self.view()['epics'], [])

    def test_update_needs_the_current_revision_and_records_close_and_reopen(self):
        epic = self.epic()
        with self.assertRaises(c.Conflict):
            pm.update_epic(self.store, epic['id'], dict(revision=9, title='결제', objective='목표', closed=False))
        closed = pm.update_epic(self.store, epic['id'], dict(revision=1, title='결제 2', objective='새 목표', closed=True))
        self.assertEqual((closed['title'], closed['closed'], closed['revision']), ('결제 2', True, 2))
        same = pm.update_epic(self.store, epic['id'], dict(revision=2, title='결제 2', objective='새 목표', closed=True))
        self.assertEqual(same['revision'], 2)
        pm.update_epic(self.store, epic['id'], dict(revision=2, title='결제 2', objective='새 목표', closed=False))
        kinds = [entry['kind'] for entry in self.view()['history']]
        self.assertEqual(kinds, ['epic_reopened', 'epic_closed', 'epic_created'])

    def test_closed_epic_takes_no_new_task_but_keeps_its_members(self):
        epic, inside, outside = self.epic(), self.task('안'), self.task('밖')
        self.plan(inside, epic)
        pm.update_epic(self.store, epic['id'], dict(revision=1, title=epic['title'], objective=epic['objective'], closed=True))
        with self.assertRaises(ValueError):
            self.plan(outside, epic)
        self.plan(inside, epic, priority=0)
        self.assertEqual(self.item(inside)['priority'], 0)
        self.assertEqual(self.view()['epics'][0]['status'], 'closed')


class PlanTests(Base):
    def test_default_plan_and_saved_plan(self):
        task, epic = self.task('로그인'), self.epic()
        self.assertEqual((self.item(task)['priority'], self.item(task)['epic_id'], self.item(task)['plan_revision']), (2, None, 0))
        saved = self.plan(task, epic, priority=1, reason='출시 일정')
        self.assertEqual((saved['priority'], saved['epic_id'], saved['revision']), (1, epic['id'], 1))
        entry = self.view()['history'][0]
        self.assertEqual((entry['kind'], entry['reason'], entry['before']['priority'], entry['after']['priority']),
                         ('task_planned', '출시 일정', 2, 1))

    def test_unchanged_plan_adds_no_history_and_keeps_the_revision(self):
        task = self.task('로그인')
        self.plan(task, priority=1)
        again = self.plan(task, priority=1)
        self.assertEqual(again['revision'], 1)
        self.assertEqual(len(self.view()['history']), 1)

    def test_stale_revision_is_a_conflict(self):
        task = self.task('로그인')
        self.plan(task, priority=1)
        with self.assertRaises(c.Conflict):
            self.plan(task, priority=0, revision=0)
        self.assertEqual(self.item(task)['priority'], 1)

    def test_rejects_invalid_priority_dependencies_and_reason(self):
        task, foreign = self.task('로그인'), self.task('다른 프로젝트', self.other)
        base = dict(revision=0, epic_id=None, priority=2, depends_on=[], reason='')
        for bad in (dict(base, priority=4), dict(base, priority='1'), dict(base, priority=True),
                    dict(base, depends_on=[task['id']]), dict(base, depends_on=[foreign['id']]),
                    dict(base, depends_on=[uuid.uuid4().hex]), dict(base, depends_on=['x']),
                    dict(base, depends_on='abc'), dict(base, reason='가' * 501), dict(base, epic_id='x'),
                    dict(base, epic_id=uuid.uuid4().hex), {k: v for k, v in base.items() if k != 'reason'}):
            with self.assertRaises(ValueError, msg=bad):
                pm.plan_task(self.store, task['id'], bad)
        self.assertEqual(self.view()['history'], [])

    def test_epic_of_another_project_is_rejected(self):
        task, epic = self.task('로그인'), self.epic(board=self.other)
        with self.assertRaises(ValueError):
            self.plan(task, epic)

    def test_dependency_cycles_are_rejected_directly_and_transitively(self):
        a, b, d = self.task('A'), self.task('B'), self.task('D')
        self.plan(b, depends=[a])
        self.plan(d, depends=[b])
        with self.assertRaises(ValueError):
            self.plan(a, depends=[b])
        with self.assertRaises(ValueError):
            self.plan(a, depends=[d])
        self.assertEqual(self.item(a)['depends_on'], [])

    def test_archived_task_cannot_be_replanned(self):
        task = self.task('로그인')
        c.update(self.store, task['id'], dict(revision=task['revision'], archived=True))
        with self.assertRaises(ValueError):
            pm.plan_task(self.store, task['id'], dict(revision=0, epic_id=None, priority=1, depends_on=[], reason=''))


class BoardTests(Base):
    def test_states_follow_task_records_and_prerequisites(self):
        done, running, waiting, blocked, ready = (self.task(n) for n in ('완료', '실행', '확인', '대기', '준비'))
        self.flow(done, 'applied', 'review')
        self.flow(running, 'running', 'code')
        self.flow(waiting, 'awaiting_plan')
        self.plan(blocked, depends=[running])
        self.plan(ready, depends=[done])
        states = {t['title']: t['state'] for t in self.view()['tasks']}
        self.assertEqual(states, {'완료': 'done', '실행': 'running', '확인': 'attention', '대기': 'blocked', '준비': 'ready'})
        self.assertEqual(self.item(blocked)['blocked_by'], [running['id']])
        self.assertEqual(self.item(ready)['blocked_by'], [])
        summary = self.view()['summary']
        self.assertEqual((summary['all'], summary['done'], summary['running'], summary['attention'], summary['blocked'],
                          summary['ready'], summary['progress']), (5, 1, 1, 1, 1, 1, 20))

    def test_empty_project_has_an_empty_board(self):
        view = self.view()
        self.assertEqual((view['tasks'], view['epics'], view['queue'], view['risks'], view['summary']['progress']), ([], [], [], [], 0))
        self.assertIn('전체 0개 작업', view['report'])

    def test_board_is_scoped_to_one_project_and_unknown_project_fails(self):
        self.task('앱 작업')
        self.task('노트 작업', self.other)
        self.assertEqual([t['title'] for t in self.view()['tasks']], ['앱 작업'])
        self.assertEqual([t['title'] for t in self.view(self.other)['tasks']], ['노트 작업'])
        for bad in ('없는-프로젝트', '', None):
            with self.assertRaises(ValueError):
                pm.board(self.store, bad)

    def test_queue_puts_decisions_first_then_startable_work_by_priority(self):
        low, high, decision, blocked = self.task('낮음'), self.task('높음'), self.task('결정'), self.task('막힘')
        self.plan(low, priority=3)
        self.plan(high, priority=0)
        self.flow(decision, 'awaiting_approval', 'review')
        self.plan(blocked, priority=1, depends=[low])
        queue = self.view()['queue']
        self.assertEqual([(e['title'], e['kind']) for e in queue], [('결정', 'decision'), ('높음', 'start'), ('낮음', 'start')])
        self.assertEqual(queue[0]['reason'], '변경 확인 필요')

    def test_prerequisite_inherits_the_urgency_of_waiting_work(self):
        first, urgent, other = self.task('기반'), self.task('긴급 기능'), self.task('보통 기능')
        self.plan(first, priority=3)
        self.plan(other, priority=1)
        self.plan(urgent, priority=0, depends=[first])
        self.assertEqual((self.item(first)['priority'], self.item(first)['effective_priority']), (3, 0))
        queue = self.view()['queue']
        self.assertEqual([e['title'] for e in queue], ['기반', '보통 기능'])
        self.assertEqual(queue[0]['reason'], 'P0 작업 「긴급 기능」의 선행 작업')
        self.assertEqual([e['inherited'] for e in queue], [True, False])

    def test_inherited_urgency_passes_through_a_chain_and_stops_at_finished_work(self):
        a, b, d = self.task('A'), self.task('B'), self.task('D')
        self.plan(a, priority=3)
        self.plan(b, priority=3, depends=[a])
        self.plan(d, priority=0, depends=[b])
        self.assertEqual(self.item(a)['effective_priority'], 0)
        self.flow(d, 'applied', 'review')
        self.assertEqual(self.item(a)['effective_priority'], 3)

    def test_epic_progress_and_status(self):
        epic, a, b = self.epic(), self.task('A'), self.task('B')
        self.assertEqual(self.view()['epics'][0]['status'], 'empty')
        self.plan(a, epic)
        self.plan(b, epic)
        self.assertEqual(self.view()['epics'][0]['status'], 'not_started')
        self.flow(a, 'applied', 'review')
        current = self.view()['epics'][0]
        self.assertEqual((current['status'], current['summary']['progress'], current['summary']['done'], current['summary']['all']),
                         ('in_progress', 50, 1, 2))
        self.flow(b, 'paused', 'code', error='검증 실패')
        self.assertEqual(self.view()['epics'][0]['status'], 'attention')
        with self.store.connect() as db:
            db.execute("DELETE FROM workspace_flows WHERE task_id=?", (b['id'],))
        self.flow(b, 'applied', 'review')
        self.assertEqual(self.view()['epics'][0]['status'], 'done')

    def test_archiving_finished_work_keeps_the_progress(self):
        epic, done, dropped, left = self.epic(), self.task('끝낸 작업'), self.task('그만둔 작업'), self.task('남은 작업')
        for task in (done, dropped):
            self.plan(task, epic)
        self.plan(left, epic, depends=[done])
        self.flow(done, 'applied', 'review')
        for task in (done, dropped):
            c.update(self.store, task['id'], dict(revision=task['revision'], archived=True))
        view = self.view()
        for summary in (view['summary'], view['epics'][0]['summary']):
            self.assertEqual((summary['done'], summary['all'], summary['progress']), (1, 2, 50))
        self.assertEqual({t['title']: t['archived'] for t in view['tasks']}, {'끝낸 작업': True, '남은 작업': False})
        self.assertEqual(self.item(left)['state'], 'ready')
        self.assertEqual([entry['title'] for entry in view['queue']], ['남은 작업'])
        self.assertEqual(view['risks'], [])
        self.flow(left, 'applied', 'review')
        self.assertEqual(self.view()['epics'][0]['status'], 'done')
        c.update(self.store, left['id'], dict(revision=left['revision'], archived=True))
        self.assertEqual((self.view()['epics'][0]['status'], self.view()['summary']['progress']), ('done', 100))

    def test_risks_report_stopped_out_of_order_and_stale_work(self):
        base, early, stopped, stale = self.task('기반'), self.task('먼저 시작'), self.task('멈춤'), self.task('오래 대기')
        self.plan(early, depends=[base])
        self.flow(early, 'running', 'code')
        self.flow(stopped, 'paused', 'validate', error='검증\n실패', budget_exhausted=True)
        old = (datetime.now(timezone.utc) - timedelta(days=5)).isoformat()
        self.flow(stale, 'awaiting_plan')
        with self.store.connect() as db:
            db.execute('UPDATE collaboration_tasks SET updated_at=? WHERE id=?', (old, stale['id']))
        risks = {risk['title']: risk for risk in self.view()['risks']}
        self.assertEqual({title: risk['kind'] for title, risk in risks.items()},
                         {'먼저 시작': 'out_of_order', '멈춤': 'stopped', '오래 대기': 'stale'})
        self.assertIn('「기반」', risks['먼저 시작']['detail'])
        self.assertIn('검증 실패', risks['멈춤']['detail'])
        self.assertIn('실행 예산 소진', risks['멈춤']['detail'])
        self.assertIn('5일째', risks['오래 대기']['detail'])
        self.assertTrue(self.item(early)['out_of_order'])

    def test_fresh_decision_is_not_a_risk(self):
        task = self.task('확인')
        self.flow(task, 'awaiting_plan')
        self.assertEqual(self.view()['risks'], [])

    def test_archived_unfinished_prerequisite_keeps_blocking_and_is_a_risk(self):
        base, feature = self.task('기반'), self.task('기능')
        self.plan(feature, depends=[base])
        c.update(self.store, base['id'], dict(revision=base['revision'], archived=True))
        item = self.item(feature)
        self.assertEqual((item['state'], item['depends_on'][0]['archived']), ('blocked', True))
        self.assertEqual([r['kind'] for r in self.view()['risks']], ['archived_prerequisite'])

    def test_report_is_dated_in_local_time(self):
        before = os.environ.get('TZ')
        def restore():
            os.environ.pop('TZ', None) if before is None else os.environ.update(TZ=before)
            time.tzset()
        self.addCleanup(restore)
        os.environ['TZ'] = 'Asia/Seoul'
        time.tzset()
        with mock.patch.object(pm, 'now', lambda: '2026-12-16T16:00:00+00:00'):
            self.assertIn('진행 보고 (2026-12-17)', self.view()['report'])

    def test_report_lists_each_section_from_stored_state(self):
        epic, done, decision, ready, blocked = self.epic('결제'), self.task('완료 작업'), self.task('결정 작업'), self.task('시작 작업'), self.task('대기 작업')
        for task in (done, decision, ready, blocked):
            self.plan(task, epic, depends=[ready] if task is blocked else [])
        self.flow(done, 'applied', 'review')
        self.flow(decision, 'awaiting_plan')
        report = self.view()['report']
        self.assertIn('# 앱 진행 보고', report)
        self.assertIn('전체 4개 작업 · 진행률 25%', report)
        self.assertIn('- 결제: 완료 1/4 (25%) · 내 확인 필요', report)
        self.assertIn('- [P2] 결정 작업 — 계획 확인 필요', report)
        self.assertIn('1. [P2] 시작 작업 — 이 작업이 끝나야 1개 작업을 시작할 수 있음', report)
        self.assertIn('- 대기 작업 ← 시작 작업', report)
        self.assertTrue(report.rstrip().endswith('## 위험·막힘\n- 없음'))


class ContextTests(Base):
    def test_unplanned_task_adds_nothing(self):
        task = self.task('로그인')
        with self.store.connect() as db:
            self.assertEqual(pm.context(db, task['id']), '')
            self.assertEqual(pm.context(db, uuid.uuid4().hex), '')

    def test_context_names_epic_priority_prerequisites_and_waiting_work(self):
        epic, base, task, later, sibling = self.epic('결제'), self.task('기반'), self.task('결제 화면'), self.task('영수증'), self.task('환불')
        self.flow(base, 'applied', 'review')
        self.plan(task, epic, priority=1, depends=[base])
        self.plan(later, depends=[task], priority=0)
        self.plan(sibling, epic)
        with self.store.connect() as db:
            text = pm.context(db, task['id'])
        self.assertIn('- 에픽: "결제" — 목표: "결제 기능을 출시한다"', text)
        self.assertIn('- 이 작업의 우선순위: P1 (높음)', text)
        self.assertIn('- 선행 작업: "기반" (원본에 반영 완료)', text)
        self.assertIn('- 이 작업을 기다리는 작업: "영수증" (P0)', text)
        self.assertIn('- 같은 에픽의 다른 작업: "환불" (시작 가능)', text)

    def test_unfinished_prerequisite_is_called_out(self):
        base, task = self.task('기반'), self.task('기능')
        self.plan(task, depends=[base])
        with self.store.connect() as db:
            self.assertIn('"기반" (아직 원본에 반영되지 않음', pm.context(db, task['id']))
            # A task that only others wait for still learns who waits for it.
            self.assertIn('- 이 작업을 기다리는 작업: "기능" (P2)', pm.context(db, base['id']))

    def test_context_is_bounded(self):
        epic, task = self.epic('결제'), self.task('기능')
        self.plan(task, epic)
        for index in range(30):
            self.plan(self.task('형제 %02d ' % index + '가' * 100), epic)
        with self.store.connect() as db:
            self.assertLessEqual(len(pm.context(db, task['id'])), 4001)

    def test_planning_stages_receive_the_context_and_later_stages_do_not(self):
        base, task = self.task('기반'), self.task('기능')
        self.plan(task, depends=[base])
        engine = workflows.Engine(self.store, None)
        state = dict(task_id=task['id'], roles=copy.deepcopy(c.DEFAULT_ROLES))
        for stage in ('preparation', 'plan'):
            self.assertIn('PM 조율 기록', engine._context(dict(state, stage=stage)))
        for stage in ('code', 'validate', 'review'):
            self.assertNotIn('PM 조율 기록', engine._context(dict(state, stage=stage)))
        plain = self.task('계획 없음')
        self.assertNotIn('PM 조율 기록', engine._context(dict(state, task_id=plain['id'], stage='plan')))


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

    def request(self, method, path, body=None):
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        self.addCleanup(connection.close)
        send = {'Host': '127.0.0.1:%d' % self.port}
        if body is not None:
            send['Content-Type'] = 'application/json'
        connection.request(method, path, None if body is None else json.dumps(body), send)
        response = connection.getresponse()
        return response.status, json.loads(response.read())

    def test_board_epic_and_plan_round_trip(self):
        base, task = self.task('기반'), self.task('기능')
        epic_id = uuid.uuid4().hex
        status, epic = self.request('POST', '/api/collaboration/pm/epics',
                                    dict(id=epic_id, board_id=self.board['id'], title='결제', objective='출시'))
        self.assertEqual((status, epic['id']), (200, epic_id))
        status, plan = self.request('POST', '/api/collaboration/pm/tasks/' + task['id'],
                                    dict(revision=0, epic_id=epic_id, priority=0, depends_on=[base['id']], reason='일정'))
        self.assertEqual((status, plan['revision']), (200, 1))
        status, closed = self.request('POST', '/api/collaboration/pm/epics/' + epic_id,
                                      dict(revision=1, title='결제', objective='출시', closed=True))
        self.assertEqual((status, closed['closed']), (200, True))
        status, view = self.request('GET', '/api/collaboration/pm?board=' + self.board['id'])
        self.assertEqual(status, 200)
        self.assertEqual([e['title'] for e in view['queue']], ['기반'])
        self.assertEqual(view['epics'][0]['status'], 'closed')
        self.assertEqual(view['priorities'], {'0': '긴급', '1': '높음', '2': '보통', '3': '낮음'})

    def test_errors_map_to_400_and_409(self):
        task = self.task('기능')
        self.assertEqual(self.request('GET', '/api/collaboration/pm?board=none')[0], 400)
        self.assertEqual(self.request('GET', '/api/collaboration/pm')[0], 400)
        body = dict(revision=0, epic_id=None, priority=1, depends_on=[], reason='')
        self.assertEqual(self.request('POST', '/api/collaboration/pm/tasks/' + task['id'], body)[0], 200)
        self.assertEqual(self.request('POST', '/api/collaboration/pm/tasks/' + task['id'], dict(body, priority=0))[0], 409)
        self.assertEqual(self.request('POST', '/api/collaboration/pm/tasks/' + task['id'], dict(body, revision=1, priority=9))[0], 400)
        self.assertEqual(self.request('POST', '/api/collaboration/pm/epics', dict(id='x'))[0], 400)

    def test_page_script_is_served(self):
        connection = HTTPConnection('127.0.0.1', self.port, timeout=10)
        self.addCleanup(connection.close)
        connection.request('GET', '/workspace-pm.js', headers={'Host': '127.0.0.1:%d' % self.port})
        response = connection.getresponse()
        self.assertEqual((response.status, response.getheader('Content-Type')), (200, 'text/javascript; charset=utf-8'))
        self.assertIn(b'WorkspacePM', response.read())


if __name__ == '__main__':
    unittest.main()

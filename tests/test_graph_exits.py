# -*- coding: utf-8 -*-
"""Sub-task graphs: what may be edited, what counts as a change or as run time, and how every state can be left."""
import time
import unittest
from kanban import collaboration as c, notifications, task_graph as g, workflows as w, workspace_overview as overview
from kanban.store import Store
from tests import test_task_graph as base


class GraphExitTests(base.GraphTests):
    test_integration_failure_reassignment_and_guarded_apply = None
    test_cycles_missing_dependencies_and_scope_validation = None
    test_node_assignment_and_verified_artifact_guard = None

    def single(self, **node):
        data = self.data()
        data['nodes'] = [dict(data['nodes'][0], **node)]
        data['validation'] = data['nodes'][0]['validation']
        return data

    def ready(self, **node):
        graph = self.graphs.create(self.single(**node))
        self.graphs.start(graph['id'])
        state = self.drive(graph)
        self.assertEqual(state['status'], 'awaiting_apply', state.get('error'))
        return state

    def test_folder_entries_cover_the_files_inside(self):
        for pattern in ('src', 'src/', './src', 'src/*', '.', 'src/app.js'):
            self.assertTrue(g.covers(pattern, 'src/app.js'), pattern)
        for pattern in ('src', 'src/', 'web', 'src/other.js'):
            self.assertFalse(g.covers(pattern, 'src2/app.js'), pattern)
        self.assertTrue(g.overlap(['./src'], ['src/app.js']))
        self.assertTrue(g.overlap(['.'], ['src/app.js']))

    def test_saved_reports_are_not_a_change_of_the_original(self):
        state = self.ready()
        (self.project / 'task-reports').mkdir()
        (self.project / 'task-reports' / 'report.html').write_text('saved meanwhile')
        evidence = self.graphs.diff(state['id'])
        (self.project / 'b.txt').write_text('edited by the user')
        with self.assertRaises(c.Conflict):
            self.graphs.apply(state['id'], evidence['digest'])
        (self.project / 'b.txt').write_text('0')
        self.assertEqual(self.graphs.apply(state['id'], evidence['digest'])['status'], 'applied')

    def test_applying_closes_the_sub_tasks(self):
        state = self.ready()
        node = state['nodes'][0]
        self.assertEqual(w.detail(self.store, node['flow_id'])['status'], 'awaiting_approval')

        def attention():
            return {item['id'] for item in overview.overview(self.store)['attention']}
        self.assertEqual(attention(), {self.root_task['id']})
        self.graphs.apply(state['id'], self.graphs.diff(state['id'])['digest'])
        self.assertEqual(w.detail(self.store, node['flow_id'])['status'], 'applied')
        self.assertEqual(attention(), set())

    def test_only_run_time_counts_towards_the_limit(self):
        graph = self.graphs.create(self.single())
        state = self.graphs.start(graph['id'])
        state['started'] = time.time() - 100000   # the server was off, or the user read the plan for a day
        self.graphs.save(state)
        state = self.drive(graph)
        self.assertEqual(state['status'], 'awaiting_apply', state.get('error'))
        self.assertGreater(self.graphs.used_seconds(state), 0)
        state.update(status='running', max_seconds=-1)
        self.graphs.save(state)
        self.graphs.tick(graph['id'])
        self.assertTrue(g.detail(self.store, graph['id'])['budget_exhausted'])

    def test_run_time_of_a_replaced_sub_task_still_counts(self):
        graph = self.graphs.create(self.data())
        self.graphs.start(graph['id'])
        state = self.drive(graph)
        replaced = state['nodes'][1]['task_id']
        state = self.graphs.reassign(graph['id'], 'b', 'FIX_B')
        self.assertIsNone(state['nodes'][1]['task_id'])
        self.assertIn(replaced, state['task_ids'])

    def test_a_finished_graph_cannot_be_paused_or_cancelled(self):
        state = self.ready()
        with self.assertRaises(ValueError):
            self.graphs.pause(state['id'])
        self.graphs.apply(state['id'], self.graphs.diff(state['id'])['digest'])
        for cancel in (False, True):
            self.assertEqual(self.graphs.pause(state['id'], cancel=cancel)['status'], 'applied')

    def interrupted(self):
        state = self.ready()
        state['status'] = 'applying'
        self.graphs.save(state)
        self.graphs = g.Engine(self.store, self.manager, self.flows)
        self.assertEqual(g.detail(self.store, state['id'])['status'], 'needs_review')
        with self.assertRaises(ValueError):
            self.graphs.pause(state['id'], cancel=True)
        return state

    def test_interrupted_apply_that_did_not_arrive(self):
        state = self.interrupted()
        with self.assertRaises(c.Conflict):
            self.graphs.settle(state['id'], 'applied')
        with self.assertRaises(ValueError):
            self.graphs.settle(state['id'], 'unknown')
        self.assertEqual(self.graphs.settle(state['id'], 'retry')['status'], 'awaiting_apply')
        self.assertEqual(self.graphs.apply(state['id'], self.graphs.diff(state['id'])['digest'])['status'], 'applied')
        self.assertEqual((self.project / 'a.txt').read_text(), '20')

    def test_interrupted_apply_that_arrived(self):
        state = self.interrupted()
        (self.project / 'a.txt').write_text('20')
        with self.assertRaises(c.Conflict):
            self.graphs.settle(state['id'], 'retry')
        self.assertEqual(self.graphs.settle(state['id'], 'applied')['status'], 'applied')
        self.assertEqual(w.detail(self.store, state['nodes'][0]['flow_id'])['status'], 'applied')

    def test_interrupted_apply_can_be_given_up(self):
        state = self.interrupted()
        self.assertEqual(self.graphs.settle(state['id'], 'cancelled')['status'], 'cancelled')
        self.assertEqual(w.detail(self.store, state['nodes'][0]['flow_id'])['status'], 'cancelled')
        self.assertEqual((self.project / 'a.txt').read_text(), '0')

    def test_finished_nodes_are_seeded_prerequisites_first(self):
        data = self.data()
        data['nodes'][0]['depends_on'] = ['b']   # listed first, but built on b
        state = self.graphs.create(data)
        for node in state['nodes']:
            node['status'] = 'done'
        self.assertEqual([n['id'] for n in self.graphs.finished(state)], ['b', 'a'])

    def test_the_longest_goal_with_scope_and_feedback_still_starts(self):
        goal = 'NODE_A' + 'g' * 9994
        files = ['a.txt'] + ['%02d' % i + 'f' * 198 for i in range(29)]
        graph = self.graphs.create(self.single(goal=goal, files=files))
        state = g.detail(self.store, graph['id'])
        state['nodes'][0]['feedback'] = 'x' * 6100
        self.graphs.save(state)
        self.graphs.start(graph['id'])
        self.graphs.tick(graph['id'])
        state = g.detail(self.store, graph['id'])
        self.assertEqual(state['nodes'][0]['status'], 'running', state.get('error'))
        self.assertIn('x' * 6100, c.detail(self.store, state['nodes'][0]['task_id'])['goal'])
        self.graphs.pause(graph['id'], cancel=True)

    def test_work_copies_are_not_projects(self):
        state = self.ready()
        kinds = {board['id']: board['kind'] for board in overview.classify(self.store.boards())}
        child = c.detail(self.store, state['nodes'][0]['task_id'])
        self.assertEqual(kinds[child['board_id']], 'worktree')
        self.assertEqual(kinds[self.root_task['board_id']], 'project')
        # Copies registered by an earlier version are recognised by their folder when the app starts.
        with self.store.connect() as db:
            db.execute("UPDATE boards SET origin='manual'")
        Store(self.store.path)
        origins = {board['id']: board['origin'] for board in self.store.boards()}
        self.assertEqual(origins[child['board_id']], 'internal')
        self.assertEqual(origins[self.root_task['board_id']], 'manual')

    def test_a_replaced_sub_task_does_not_notify(self):
        state = self.ready()
        state['nodes'][0].update(task_id=None, flow_id=None)
        self.graphs.save(state)
        self.assertFalse([key for key in notifications.waiting(self.store) if key.startswith('flow:')])


if __name__ == '__main__':
    unittest.main()

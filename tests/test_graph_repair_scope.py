import unittest
from unittest.mock import MagicMock

from kanban import task_graph as graph
from kanban.remote_graph import CHILD_GOAL


class RepairScopeTests(unittest.TestCase):
    def test_repair_defers_only_downstream_outputs(self):
        def node(name, path, *parents):
            return dict(id=name, files=[path], goal=name+' criteria', status='done',
                        depends_on=list(parents))

        ui = node('ui', 'web/report.js')
        sibling = node('other', 'web/other.js')
        checks = node('checks', 'scripts/check.cjs', 'ui', 'other')
        report = node('report', 'results.txt', 'checks')
        nodes = [checks, sibling, report, ui]
        state = dict(nodes=nodes, order=graph.order(nodes), autonomous=True,
                     replans=0, max_replans=1, goal='UI and regression tests')
        engine = graph.Engine(MagicMock(), None, None)
        engine.save = MagicMock()
        engine.integration_failure(state, 'web/report.js overflow')

        prompt = graph.child_goal(state, ui)
        self.assertIn('ui criteria', prompt)
        self.assertIn('수정 범위: web/report.js\n', prompt)
        self.assertIn('checks → scripts/check.cjs', prompt)
        self.assertIn('report → results.txt', prompt)
        self.assertNotIn('web/other.js', prompt)
        self.assertNotIn('checks criteria', prompt)
        self.assertIn('반려하지 마세요', prompt)
        self.assertEqual(sibling['status'], 'done')
        later = graph.child_goal(state, checks)
        self.assertIn('checks criteria', later)
        self.assertIn('수정 범위: scripts/check.cjs\n', later)
        self.assertNotIn('checks →', later)

    def test_deferred_paths_cannot_crowd_out_owner_or_failure(self):
        paths = ['x'*200]*30
        owner = dict(id='a', goal='g'*10000, files=paths, depends_on=[],
                     auto_repair=True, feedback='e'*2100)
        nodes = [owner]+[dict(id=str(i), files=paths, depends_on=['a']) for i in range(7)]
        prompt = graph.child_goal(dict(order=graph.order(nodes), nodes=nodes), owner)
        self.assertLessEqual(len(prompt), CHILD_GOAL)
        self.assertIn(owner['goal'], prompt)
        self.assertTrue(prompt.endswith(', '.join(paths)+'\n'+owner['feedback']))

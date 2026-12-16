import json
from pathlib import Path
import tempfile
import unittest
import uuid
from kanban import collaboration as c, task_graph as g
from kanban.store import Store
from kanban.team_preparation import parse

ASSIGNMENTS = {stage: dict(tool='codex', model='qa', effort='medium') for stage in c.ROLES}


def role(identifier, stage='code', files=None, depends_on=(), stages=None):
    item = dict(id=identifier, name=identifier.upper(), reason='r', goal='g-' + identifier, scope='s', deliverable='d',
                acceptance='a', stage=stage, stages=stages or ['plan', stage], depends_on=list(depends_on))
    if files is not None:
        item['files'] = files
    return item


def brief(*roles):
    return dict(objective='o', evidence=['seen app.py'], questions=[], excluded=[], roles=[*roles, role('qa', 'test', stages=['test'])])


class ProposalTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(); self.addCleanup(folder.cleanup)
        self.store = Store(Path(folder.name) / 'db.sqlite3')
        board = self.store.create_board('P', folder.name)
        self.task = c.create(self.store, dict(id=uuid.uuid4().hex, board_id=board['id'], title='t', goal='goal', roles=ASSIGNMENTS))

    def flow(self, data):
        prepared = parse(json.dumps(data), ASSIGNMENTS)
        identifier = uuid.uuid4().hex
        state = dict(id=identifier, task_id=self.task['id'], status='awaiting_plan', stage='plan', preparation=prepared,
                     plan='approved plan text', validation=['python3', '-m', 'unittest'], max_seconds=1800)
        with self.store.connect() as db:
            db.execute('INSERT INTO workspace_flows VALUES (?,?,?,?,?,?)',
                       (identifier, self.task['id'], state['status'], json.dumps(state), '{}', 'now'))
        return identifier

    def test_files_scope_is_optional_and_validated(self):
        self.assertNotIn('files', parse(json.dumps(brief(role('api'))), ASSIGNMENTS)['roles'][0])
        self.assertEqual(parse(json.dumps(brief(role('api', files=['api/*.py']))), ASSIGNMENTS)['roles'][0]['files'], ['api/*.py'])
        for bad in (['/etc/passwd'], ['../x'], ['.git/config'], 'api.py', []):
            with self.assertRaises(ValueError):
                parse(json.dumps(brief(role('api', files=bad))), ASSIGNMENTS)

    def test_independent_scopes_become_parallel_nodes(self):
        proposal = g.propose(self.store, self.flow(brief(role('api', files=['api/*.py']), role('web', files=['web/app.js']))))
        self.assertEqual(proposal['mode'], 'graph')
        nodes = proposal['definition']['nodes']
        self.assertEqual([n['files'] for n in nodes], [['api/*.py'], ['web/app.js']])
        self.assertEqual(proposal['definition']['max_parallel'], 2)
        self.assertTrue(all('approved plan text' in n['goal'] for n in nodes))
        g.definition(proposal['definition'])

    def test_overlap_merges_roles_and_dependencies_serialize(self):
        proposal = g.propose(self.store, self.flow(brief(
            role('api', files=['api/*.py']), role('schema', files=['api/models.py']),
            role('web', files=['web/app.js'], depends_on=['api']))))
        self.assertEqual(proposal['mode'], 'graph')
        self.assertEqual(sorted(map(sorted, proposal['role_map'].values())), [['api', 'schema'], ['web']])
        web = next(n for n in proposal['definition']['nodes'] if n['files'] == ['web/app.js'])
        self.assertEqual(len(web['depends_on']), 1)
        self.assertEqual(proposal['definition']['max_parallel'], 1)

    def test_single_flow_when_unscoped_merged_or_single(self):
        cases = [brief(role('api', files=['api/*.py'])),
                 brief(role('api', files=['api/*.py']), role('web')),
                 brief(role('api', files=['src/*']), role('web', files=['src/web.js']))]
        for data in cases:
            self.assertEqual(g.propose(self.store, self.flow(data))['mode'], 'single')
        legacy = uuid.uuid4().hex
        with self.store.connect() as db:
            db.execute('INSERT INTO workspace_flows VALUES (?,?,?,?,?,?)',
                       (legacy, self.task['id'], 'applied', json.dumps(dict(id=legacy, task_id=self.task['id'], status='applied')), '{}', 'now'))
        self.assertEqual(g.propose(self.store, legacy)['mode'], 'single')


if __name__ == '__main__':
    unittest.main()

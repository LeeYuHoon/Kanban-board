"""Isolated workspace server for UI/API checks.

Runs the real request handler, workflow engine and run supervisor against a temporary
database, a temporary Git project and stand-in `claude`/`codex` commands (the fake CLI
from tests/test_workflows.py). It never opens the user's database, never binds 31229 and
never calls a real model.

    python3 scripts/workspace_qa_server.py <empty-or-reusable-directory> [research]

Prints `READY <port> <task-id>`; the launcher token is in <directory>/access.json.
"""
import json
import os
import signal
import sys
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from tests.test_workflows import FLOW_FAKE  # noqa: E402
from kanban import capabilities, collaboration as c, executions as r, model_catalog as m, task_graph, tool_registry  # noqa: E402
from kanban.execution_auth import Access  # noqa: E402
from kanban.notifications import Notifier  # noqa: E402
from kanban.server import Server, handler  # noqa: E402
from kanban.store import Store, now  # noqa: E402
from kanban.workflows import Engine  # noqa: E402


def main():
    root = Path(sys.argv[1]).resolve()
    root.mkdir(parents=True, exist_ok=True)
    project, second = root / 'project', root / 'notes-app'
    binaries = root / 'bin'
    binaries.mkdir(exist_ok=True)
    for name in ('claude', 'codex'):
        path = binaries / name
        path.write_text('#!' + sys.executable + '\n' + FLOW_FAKE)
        path.chmod(0o700)
    os.environ['PATH'] = str(binaries) + os.pathsep + os.environ['PATH']
    for folder in (project, second):
        if not (folder / '.git').exists():
            folder.mkdir(exist_ok=True)
            for args in (('init',), ('config', 'user.name', 'QA'), ('config', 'user.email', 'qa@example.invalid')):
                r.git(folder, *args)
            (folder / 'app.py').write_text('ANSWER=0\n')
            (folder / 'test_app.py').write_text('import unittest\nfrom app import ANSWER\nclass Test(unittest.TestCase):\n'
                                                ' def test_answer(self):self.assertEqual(ANSWER,42)\n')
            (folder / 'input.txt').write_text('original')
            (folder / 'AGENTS.md').write_text('# 규칙\n- 변경 전 테스트를 실행한다.\n')
            r.git(folder, 'add', '.')
            r.git(folder, 'commit', '-m', 'fixture')
    store = Store(root / 'state' / 'qa.sqlite3')
    if not store.boards():
        board = store.create_board('QA 프로젝트', str(project))
        other = store.create_board('노트 앱', str(second))
        # Collected-session boards: a real linked worktree, a removed worktree and a scratch folder.
        worktree = root / 'project-wt'
        r.git(project, 'worktree', 'add', '-q', str(worktree), '-b', 'feature-a')
        with store.connect() as db:
            for name, directory in (('feature-a', str(worktree)),
                                    ('removed-branch', str(project / '.claude' / 'worktrees' / 'removed-branch')),
                                    ('scratch-session', '/private/tmp/qa-scratch-' + uuid.uuid4().hex[:6])):
                db.execute("INSERT INTO boards (id,name,directory,created_at,origin) VALUES (?,?,?,?,'session')",
                           (uuid.uuid4().hex, name, directory, now()))
        roles = {key: dict(tool='codex', model='qa', effort='medium') for key in c.ROLES}
        task = c.create(store, dict(id=uuid.uuid4().hex, board_id=board['id'], title='정답 상수 수정',
                                    goal='ANSWER를 42로 변경한다.\n테스트가 통과해야 한다.', roles=roles))
        c.create(store, dict(id=uuid.uuid4().hex, board_id=other['id'], title='노트 검색 개선',
                             goal='검색 결과가 없을 때 안내를 보여 준다.', roles=roles))
        archived = c.create(store, dict(id=uuid.uuid4().hex, board_id=board['id'], title='예전 정리 작업',
                                        goal='사용하지 않는 파일을 정리한다.', roles=roles))
        c.update(store, archived['id'], dict(revision=archived['revision'], archived=True))
    else:
        task = c.listing(store)['tasks'][-1]
    m.claude_metadata = lambda: [{'value': 'qa', 'resolvedModel': 'qa', 'displayName': 'QA Claude',
                                  'supportedEffortLevels': ['low', 'medium', 'high']}]
    m.codex_metadata = lambda: [{'model': 'qa', 'displayName': 'QA Codex',
                                 'supportedReasoningEfforts': [{'reasoningEffort': 'medium'}, {'reasoningEffort': 'high'}]}]
    m.ollama_models = lambda: {'models': [m.model('', '모델을 선택하세요', ['medium']), m.model('qa-local:1b', 'qa-local:1b', ['on'])],
                               'note': 'QA 로컬 모델 목록'}
    models = m.Catalog(store)
    models.refresh()
    if models.worker:
        models.worker.join(3)
    capabilities.host_version = lambda host: '1.0'
    if not tool_registry.listing(store):
        skill = root / 'review-skill'
        skill.mkdir(exist_ok=True)
        (skill / 'SKILL.md').write_text('Read app.py and verify ANSWER equals 42.')
        release = tool_registry.register(store, dict(directory=str(skill), metadata=dict(
            name='answer-review', version='1.0', kind='skill', source='QA fixture', license='MIT', hosts=['codex'],
            capabilities=['answer-check'], permissions=['project.read'], dependencies=[], entrypoint=[])))
        tool_registry.install(store, release['id'], True)
        combo = dict(host='codex', host_version='1.0', model='qa', device='main', auth='configured', permissions=['project.read'])
        for stage in ('metadata', 'connection', 'task'):
            capabilities.record(store, release['id'], combo, stage, 'passed', 'fixture evidence')
    # Research runs use a stand-in CLI that prints a fixed report; no web request is made.
    from tests.test_research import FAKE, with_draft
    from kanban import research
    fake = root / 'research-fake.py'
    fake.write_text(FAKE)
    # Opt-in: the other screen checks count the installed tools of the seeded database.
    if 'research' in sys.argv[2:] and not any(tool['name'] == 'research-market' for tool in tool_registry.listing(store)):
        method = root / 'research-skill'
        method.mkdir(exist_ok=True)
        (method / 'SKILL.md').write_text('Estimate the market size with sources.')
        release = tool_registry.register(store, dict(directory=str(method), metadata=dict(
            name='research-market', version='1.0', kind='skill', source='QA fixture', license='MIT', hosts=['claude', 'codex'],
            capabilities=['research.market-sizing'], permissions=['project.read'], dependencies=[], entrypoint=[])))
        tool_registry.install(store, release['id'], True)
    researcher = research.Manager(store, models, command_factory=lambda tool, model, effort, session=None, web=True: [
        sys.executable, str(fake), tool, 'slow' if (root / 'research-slow').exists() else 'ok', str(root / 'research-seen.json'), with_draft()])
    runner = r.Manager(store, models)
    flows = Engine(store, runner)
    flows.start_polling()
    graphs = task_graph.Engine(store, runner, flows)
    graphs.start_polling()
    access = Access(root / 'access.json')
    class Shown:   # records what would be shown; no notification app is built or opened
        def build(self):
            pass

        def send(self, messages, base):
            with open(root / 'notifications.jsonl', 'a') as stream:
                stream.writelines(json.dumps(message, ensure_ascii=False) + '\n' for message in messages)
    notifier = Notifier(store, 0, app=Shown(), interval=.2)
    notifier.start()
    server = Server(('127.0.0.1', 0), handler(store, models=models, runner=runner, access=access, flows=flows, graphs=graphs, research=researcher, notifier=notifier))
    signal.signal(signal.SIGTERM, lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
    print('READY ' + str(server.server_address[1]) + ' ' + task['id'], flush=True)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        notifier.stop()
        researcher.stop()
        graphs.stop()
        flows.stop()
        runner.stop()
        models.stop()
        server.server_close()


if __name__ == '__main__':
    main()

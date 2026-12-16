"""Do real Claude and Codex testers see the captures of the browser check? Temporary project only.

The page draws a number that is computed by a long loop and never appears in the code or in the text report,
so naming it proves the image was read. Consumes a small amount of quota.

    python3 scripts/real_browser_check.py [claude] [codex]
"""
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kanban import collaboration as c, executions as runs, workflows  # noqa: E402
from kanban.store import Store  # noqa: E402
from kanban.workspace_artifacts import capture  # noqa: E402

PAGE = '''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>번호표</title>
<h1>번호표</h1><canvas id="c" width="320" height="120"></canvas><script>
let n=%d;for(let i=0;i<500000;i++)n=(n*48271)%%2147483647;
const g=document.querySelector('#c').getContext('2d');g.font='64px sans-serif';g.fillText(String(n%%90000+10000),20,85);
</script></html>
'''
GOAL = ('번호표 화면(index.html)을 만든다. 완료 조건: 1) 휴대폰 폭에서 제목과 번호가 잘리지 않고 보인다. '
        '2) 검수자는 화면에 실제로 그려진 다섯 자리 번호를 판단 근거(summary)에 적는다.')


class Catalog:
    def snapshot(self):
        return {'tools': {name: {'models': [{'value': '', 'efforts': ['medium']}]} for name in ('claude', 'codex')}}


def judge(tool, seed):
    number = seed
    for _ in range(500000):
        number = number * 48271 % 2147483647
    expected = str(number % 90000 + 10000)
    with tempfile.TemporaryDirectory(prefix='kanban-browser-') as folder:
        root = Path(folder)
        project = root / 'project'
        project.mkdir()
        (project / 'index.html').write_text(PAGE % seed)
        for args in (('init',), ('config', 'user.name', 'QA'), ('config', 'user.email', 'qa@example.invalid'), ('add', '.'), ('commit', '-m', 'fixture')):
            runs.git(project, *args)
        store = Store(root / 'state' / 'qa.sqlite3')
        board = store.create_board('browser', str(project))
        roles = {role: dict(tool=tool, model='', effort='medium') for role in c.ROLES}
        task = c.create(store, dict(id=uuid.uuid4().hex, board_id=board['id'], title='번호표', goal=GOAL, roles=roles))
        manager = runs.Manager(store, Catalog())
        engine = workflows.Engine(store, manager)
        try:
            flow = engine.create(task['id'], dict(id=uuid.uuid4().hex, revision=1, validation=['python3', '-c', 'pass'], max_retries=0, browser=dict(paths=[], command=None)))
            # Start at the programmatic checks: planning and coding are not what is being measured.
            flow.update(stage='validate', plan=GOAL, baseline={}, verified_digest=capture(project)['digest'])
            engine._save(flow)
            deadline = time.monotonic() + 420
            while time.monotonic() < deadline:
                engine.tick(flow['id'])
                flow = workflows.detail(store, flow['id'])
                if flow['status'] not in workflows.ACTIVE or flow['stage'] == 'review':
                    break
                time.sleep(.3)
            said = json.dumps([flow.get('feedback'), flow.get('unverified_pending')], ensure_ascii=False)
            return dict(tool=tool, expected=expected, seen=expected in said, stage=flow['stage'], status=flow['status'], error=flow.get('error'),
                        pages=[(p['viewport'], p['problems'], p['notes']) for p in (flow.get('browser') or {}).get('pages', [])], said=said[:2000])
        finally:
            engine.stop()
            manager.stop()


def main():
    report = [judge(tool, seed) for tool, seed in zip(sys.argv[1:] or ('claude', 'codex'), (20261216, 4177))]
    (Path(__file__).resolve().parents[1] / '.local' / 'real-browser-check.json').write_text(json.dumps(report, ensure_ascii=False, indent=1))
    for item in report:
        print(json.dumps(item, ensure_ascii=False))
    raise SystemExit(0 if all(item['seen'] for item in report) else 1)


if __name__ == '__main__':
    main()

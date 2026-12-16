"""Do real Claude and Codex testers use the recorded presses? Temporary project only.

A correct page with tabs and a copy button should pass without asking the user to try the button; the same page
copying its columns in the wrong order should fail. Consumes a small amount of quota.

    python3 scripts/real_click_check.py [claude] [codex]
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
from scripts.real_browser_check import Catalog  # noqa: E402

PAGE = '''<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>간식 목록</title>
<style>body{font:18px sans-serif;margin:24px}button{font:inherit;padding:8px 14px}td,th{padding:6px 14px;text-align:left}</style>
<h1>간식 목록</h1><p><button id="a">과일</button> <button id="b">과자</button></p>
<table><thead><tr><th>이름</th><th>가격</th><th>수량</th></tr></thead><tbody id="rows"></tbody></table><p><button id="copy">표 복사</button> <span id="done" role="status"></span></p>
<script>
const data={a:[['사과',1000,3],['배',2000,1]],b:[['쿠키',1500,4],['젤리',700,9]]},$=id=>document.getElementById(id);let now='a';
function draw(key){now=key;$('rows').innerHTML=data[key].map(r=>'<tr>'+r.map(v=>'<td>'+v+'</td>').join('')+'</tr>').join('');$('done').textContent='';}
$('a').onclick=()=>draw('a');$('b').onclick=()=>draw('b');draw('a');
$('copy').onclick=async()=>{await navigator.clipboard.writeText(data[now].map(([name,price,count])=>[%s].join('\\t')).join('\\n'));$('done').textContent='복사했습니다';};
</script></html>
'''
GOAL = ('간식 목록 화면(index.html)을 만든다. 완료 조건: 1) 과일·과자 버튼을 누르면 해당 목록이 표에 나온다. '
        '2) 표 복사 버튼을 누르면 지금 보이는 목록이 이름, 가격, 수량 순서의 탭 구분 텍스트로 복사된다. 3) 데스크톱과 휴대폰 폭에서 잘리지 않는다.')


def judge(tool, columns):
    with tempfile.TemporaryDirectory(prefix='kanban-click-') as folder:
        root = Path(folder)
        project = root / 'project'
        project.mkdir()
        (project / 'index.html').write_text(PAGE % columns)
        for args in (('init',), ('config', 'user.name', 'QA'), ('config', 'user.email', 'qa@example.invalid'), ('add', '.'), ('commit', '-m', 'fixture')):
            runs.git(project, *args)
        store = Store(root / 'state' / 'qa.sqlite3')
        board = store.create_board('click', str(project))
        roles = {role: dict(tool=tool, model='', effort='medium') for role in c.ROLES}
        task = c.create(store, dict(id=uuid.uuid4().hex, board_id=board['id'], title='간식 목록', goal=GOAL, roles=roles))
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
            pending = (flow.get('unverified_pending') or {}).get('result')
            verdict = 'unverified' if pending else 'pass' if flow['stage'] == 'review' else 'fail' if '"verdict": "fail"' in (flow.get('feedback') or '') else 'stopped'
            return dict(tool=tool, columns=columns, verdict=verdict, asked=[item['item'] for item in (pending or {}).get('unverified', [])],
                        said=(flow.get('feedback') or '')[:1500], summary=(pending or {}).get('summary'), error=flow.get('error'),
                        clicks=[(k['label'], k['result']) for p in (flow.get('browser') or {}).get('pages', []) for k in p.get('clicks', [])])
        finally:
            engine.stop()
            manager.stop()


def main():
    report = [dict(judge(tool, columns), expected=expected) for tool in sys.argv[1:] or ('claude', 'codex')
              for columns, expected in (('name,price,count', 'pass'), ('name,count,price', 'fail'))]
    (Path(__file__).resolve().parents[1] / '.local' / 'real-click-check.json').write_text(json.dumps(report, ensure_ascii=False, indent=1))
    for item in report:
        print(json.dumps(item, ensure_ascii=False))
    raise SystemExit(0 if all(item['verdict'] == item['expected'] for item in report) else 1)


if __name__ == '__main__':
    main()

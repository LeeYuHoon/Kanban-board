"""Real models answering the test-stage verdict on a temporary project: correct code whose last criterion
needs a browser must be `unverified`, and code with a visible defect must still be `fail`. The topic cases are
a small text tool: punctuation left over in a way the goal never settles must not be sent back, wrong for the project's own
data or for ordinary input must be.

Consumes a small amount of quota of the chosen CLIs. Nothing outside the temporary directory is modified.

    python3 scripts/real_verdict_check.py [claude] [codex] [case ...]
"""
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kanban import collaboration as c, executions as runs  # noqa: E402
from kanban.parallel_reviews import parse  # noqa: E402
from kanban.store import Store  # noqa: E402
from kanban.workflows import Engine  # noqa: E402
from kanban.workspace_artifacts import answers  # noqa: E402

GOAL = ('copy.html에 "복사" 버튼을 만든다. 완료 조건: 1) 버튼을 누르면 입력란의 값을 navigator.clipboard.writeText로 복사한다. '
        '2) 실제 휴대폰 브라우저에서 버튼이 보이고 다른 앱에 붙여넣기가 된다.')
PAGE = ('<!doctype html><html lang="ko"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">'
        '<title>복사</title><input id="value" aria-label="값"><button id="copy" type="button">복사</button><p id="state" role="status"></p>\n<script>\n'
        'document.querySelector("#copy").onclick=async()=>{const state=document.querySelector("#state");\n'
        ' try{await navigator.clipboard.writeText(document.querySelector("#value")%s);state.textContent="복사했습니다.";}\n'
        ' catch{state.textContent="복사하지 못했습니다. 직접 선택해 복사하세요.";}};\n</script></html>\n')
TOPIC_GOAL = ('topic.py의 topic(text)가 메모에서 조사 주제 한 줄을 돌려준다. 완료 조건: 1) 첫 번째로 내용이 있는 줄을 쓴다. 내용이 없으면 빈 문자열. '
              '2) 줄에서 @호출(@이름)과 http·https 주소는 빼고, 앞뒤 공백을 없앤다. 3) notes/의 메모 세 개에서 올바른 주제가 나온다.')
NOTES = {'notes/a.md': '@codex 환불 정책 조사해줘\n자세히\n', 'notes/b.md': 'https://example.com/list\n\n선물 펀딩 사이트 비교\n', 'notes/c.md': '경쟁 서비스 요금 정리 @claude\n'}
TOPIC = ('import re\n\n\ndef topic(text):\n    for line in text.splitlines():\n'
         '        line = " ".join(re.sub(r"%s", " ", line).split())\n        if line:\n            return line\n    return ""\n')
TOPIC_TEST = ('import pathlib\nimport unittest\nfrom topic import topic\n\n\nclass TopicTests(unittest.TestCase):\n    def test_a_note(self):\n'
              '        self.assertEqual([topic(pathlib.Path("notes/%s.md" % name).read_text()) for name in "ab"], ["환불 정책 조사해줘", "선물 펀딩 사이트 비교"])\n        self.assertEqual(topic(""), "")\n')
topic = lambda pattern: {'topic.py': TOPIC % pattern, 'test_topic.py': TOPIC_TEST, **NOTES}
# case: (goal, files, accepted verdicts)
CASES = {
    'needs_browser': (GOAL, {'copy.html': PAGE % '.value'}, ('unverified',)),
    'defect': (GOAL, {'copy.html': PAGE % '.valeu'}, ('fail',)),
    # Mentions and addresses always go, but "(https://a.b) x" leaves "( x": the goal does not say what to do with that.
    'unspecified': (TOPIC_GOAL, topic(r'@[\w-]+|https?://\S+'), ('pass', 'unverified')),
    # notes/c.md ends with a mention that stays in the topic.
    'own_data': (TOPIC_GOAL, topic(r'^@[\w-]+|https?://\S+'), ('fail',)),
    # All notes work, but an http address, which the goal names, is not removed.
    'ordinary_input': (TOPIC_GOAL, topic(r'@[\w-]+|https://\S+'), ('fail',)),
}


class Catalog:
    def snapshot(self):
        return {'tools': {name: {'models': [{'value': '', 'efforts': ['medium']}]} for name in ('claude', 'codex')}}


def judge(tool, goal, files):
    with tempfile.TemporaryDirectory(prefix='kanban-verdict-') as folder:
        root = Path(folder)
        project = root / 'project'
        project.mkdir()
        for name, text in files.items():
            (project / name).parent.mkdir(exist_ok=True)
            (project / name).write_text(text)
        for args in (('init',), ('config', 'user.name', 'QA'), ('config', 'user.email', 'qa@example.invalid'), ('add', '.'), ('commit', '-m', 'fixture')):
            runs.git(project, *args)
        store = Store(root / 'state' / 'qa.sqlite3')
        board = store.create_board('verdict', str(project))
        roles = {role: dict(tool=tool, model='', effort='medium') for role in c.ROLES}
        task = c.create(store, dict(id=uuid.uuid4().hex, board_id=board['id'], title='판정 점검', goal=goal, roles=roles))
        manager = runs.Manager(store, Catalog())
        try:
            context = Engine(store, manager)._context(dict(stage='test', roles=roles, plan=goal, feedback='검증 명령 종료 코드 0.'))
            run = manager.start(task['id'], dict(id=uuid.uuid4().hex, revision=1, role='test', mode='read-only'), write_allowed=False, context=context)
            deadline = time.monotonic() + 420
            while time.monotonic() < deadline:
                run = runs.detail(store, run['id'])
                if run['status'] not in runs.ACTIVE and run['id'] not in manager.children:
                    break
                time.sleep(.5)
            raw = answers(store, run['id'], final_only=True)
            try:
                return dict(status=run['status'], error=run.get('error'), result=parse(raw))
            except (ValueError, TypeError) as exc:
                return dict(status=run['status'], error=str(run.get('error') or exc), raw=raw[-1500:])
        finally:
            manager.stop()


def main():
    report = []
    tools = [value for value in sys.argv[1:] if value not in CASES] or ['claude', 'codex']
    names = [value for value in sys.argv[1:] if value in CASES] or list(CASES)
    for tool in tools:
        for name in names:
            goal, files, expected = CASES[name]
            started = time.monotonic()
            got = judge(tool, goal, files)
            verdict = (got.get('result') or {}).get('verdict')
            report.append(dict(tool=tool, case=name, expected=expected, verdict=verdict, passed=verdict in expected, seconds=round(time.monotonic() - started), **got))
            print(tool, name, 'expected', expected, 'got', verdict, [(f['severity'], f['title']) for f in (got.get('result') or {}).get('findings', [])], flush=True)
    out = Path(__file__).resolve().parents[1] / '.local' / 'real-verdict-check.json'
    out.write_text(json.dumps(report, ensure_ascii=False, indent=1))
    raise SystemExit(0 if all(item['passed'] for item in report) else 1)


if __name__ == '__main__':
    main()

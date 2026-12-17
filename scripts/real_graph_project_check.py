# -*- coding: utf-8 -*-
"""Real Claude/Codex check of a small project split into three sub-tasks, two of them in parallel.

Uses account quota. Only a project created in --folder (or a temporary folder) is modified. The models write
their own plans, which are approved unchanged, and what they could not verify is recorded and confirmed. The
result is judged by tests the models never see.
"""
import argparse
import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time
import uuid
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from scripts.real_policy_check import Defaults
from kanban import collaboration as c, executions as r, notifications, policies, task_graph as g, workflows as w, workspace_overview as overview
from kanban.store import Store

GOAL = ('텍스트 파일의 단어 빈도를 표로 보여 주는 명령줄 도구를 만든다. `python3 cli.py 파일 [--top N]` 을 실행하면 '
        '자주 나온 단어부터 표로 출력한다.')
COUNTER = ('counting 패키지를 만든다. counting/core.py 에 count_words(text) 와 top(counts, n) 을 구현한다.\n'
           '- count_words: 대소문자를 구분하지 않고 소문자로 세어 dict 로 돌려준다. 단어는 글자·숫자와 작은따옴표로 이루어진다(don\'t 는 한 단어). 한글 단어도 센다.\n'
           '- top: (단어, 횟수) 목록을 횟수 내림차순, 같으면 단어 오름차순으로 n개까지 돌려준다.\n'
           '- counting/__init__.py 와 unittest 테스트 counting/test_core.py 도 만든다.')
TABLE = ('tables 패키지를 만든다. tables/render.py 에 render(rows, headers) 를 구현한다.\n'
         '- rows 는 튜플 목록, headers 는 문자열 튜플이다. 첫 줄은 머리글, 둘째 줄은 열 너비만큼의 "-" 이고 열 사이는 공백 두 칸이다.\n'
         '- 숫자 열은 오른쪽, 나머지 열은 왼쪽으로 맞춘다. 줄 끝 공백은 없앤다. 줄바꿈으로 이은 문자열을 돌려주고 마지막 줄바꿈은 붙이지 않는다. rows 가 비면 머리글과 구분선만 돌려준다.\n'
         '- 모든 셀은 빈 문자열이 아니고 줄바꿈이 없는 문자열이나 정수이며, 각 행의 길이는 headers 와 같다. 그 밖의 입력은 다루지 않아도 된다.\n'
         '- tables/__init__.py 와 unittest 테스트 tables/test_render.py 도 만든다.')
CLI = ('cli.py 를 만든다. 이미 있는 counting.core 의 count_words, top 과 tables.render 의 render 를 그대로 불러 쓴다. 두 패키지는 수정하지 않는다.\n'
       '- `python3 cli.py 파일 [--top N]` (기본 10). 머리글은 word, count 이다. 파일은 UTF-8 로 읽는다.\n'
       '- 파일이 없으면 표준 오류에 한 줄로 알리고 종료 코드 2 로 끝난다. --top 이 1보다 작아도 종료 코드 2 이다.\n'
       '- unittest 테스트 test_cli.py 도 만든다.')
# Never shown to the models.
JUDGE = r'''
import pathlib,subprocess,sys,tempfile,unittest
from counting.core import count_words,top
from tables.render import render
class Judge(unittest.TestCase):
    def run_cli(self,*args):return subprocess.run([sys.executable,'cli.py',*args],capture_output=True,text=True)
    def test_words(self):
        self.assertEqual(count_words("Don't stop. don't STOP, 사과 사과!"),{"don't":2,'stop':2,'사과':2})
        self.assertEqual(count_words(''),{})
        self.assertEqual(top({'b':2,'a':2,'c':3},2),[('c',3),('a',2)])
    def test_table(self):
        self.assertEqual(render([('apple',12),('fig',3)],('word','count')),'word   count\n-----  -----\napple     12\nfig        3')
        self.assertEqual(render([],('word','count')),'word  count\n----  -----')
    def test_command(self):
        with tempfile.TemporaryDirectory() as d:
            f=pathlib.Path(d)/'t.txt';f.write_text('b a b c a b',encoding='utf-8')
            done=self.run_cli(str(f),'--top','2')
            self.assertEqual((done.returncode,done.stdout.strip().splitlines()),(0,['word  count','----  -----','b         3','a         2']))
            self.assertEqual(self.run_cli(str(f),'--top','0').returncode,2)
            missing=self.run_cli(str(f)+'.no');self.assertEqual((missing.returncode,missing.stdout),(2,''));self.assertEqual(len(missing.stderr.strip().splitlines()),1)
unittest.main()
'''


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--folder', help='empty folder to keep the project and database in')
    folder = parser.parse_args().folder
    root = Path(folder or tempfile.mkdtemp(prefix='kanban-real-graph-project-')).resolve()
    project = root / 'project'
    project.mkdir(parents=True)
    (project / 'README.md').write_text('# 단어 빈도 도구\n')
    (project / 'AGENTS.md').write_text('# 규칙\n- Python 표준 라이브러리만 쓴다.\n- 테스트는 unittest 로 쓴다.\n- 커밋·푸시·네트워크 접근을 하지 않는다.\n')
    store = Store(root / 'state' / 'db.sqlite3')
    board = store.create_board('단어 빈도 도구', str(project))
    draft = policies.preview(store, board['id'])
    policies.approve(store, dict(draft_id=draft['id'], body=draft['body'], acknowledged=True))
    roles = copy.deepcopy(c.DEFAULT_ROLES)
    task = c.create(store, dict(id=uuid.uuid4().hex, board_id=board['id'], title='단어 빈도 도구', goal=GOAL, roles=roles))
    def coder(tool):
        return dict(roles, code=dict(tool=tool, model='', effort='medium'))
    tests = ['python3', '-m', 'unittest', 'discover', '-v']
    nodes = [dict(id='count', title='단어 세기', goal=COUNTER, files=['counting'], depends_on=[], validation=['python3', '-m', 'unittest', 'counting.test_core'], roles=coder('claude')),
             dict(id='table', title='표 출력', goal=TABLE, files=['tables/'], depends_on=[], validation=['python3', '-m', 'unittest', 'tables.test_render'], roles=coder('codex')),
             dict(id='cli', title='명령줄', goal=CLI, files=['cli.py', 'test_cli.py'], depends_on=['count', 'table'], validation=['python3', '-m', 'unittest', 'test_cli'], roles=coder('claude'))]
    runner = r.Manager(store, Defaults())
    runner.configure({'parallelism': 2})
    flows = w.Engine(store, runner)
    graphs = g.Engine(store, runner, flows)
    graph = graphs.create(dict(task_id=task['id'], nodes=nodes, validation=tests, max_parallel=2, max_replans=1, max_seconds=5400))
    started, last, report, parallel = time.monotonic(), None, dict(folder=str(root), plans={}, asked=[], resumed=[], problems=[]), False
    def say(**values):
        print(json.dumps(dict(minute=round((time.monotonic() - started) / 60, 1), **values), ensure_ascii=False), flush=True)
    flows.start_polling()
    graphs.start_polling()
    graphs.start(graph['id'])
    try:
        while time.monotonic() - started < 6000:
            state = g.detail(store, graph['id'])
            stages = {}
            for node in state['nodes']:
                if not node['flow_id']:
                    stages[node['id']] = node['status']
                    continue
                try:
                    flow = w.detail(store, node['flow_id'])
                except ValueError:
                    continue
                stages[node['id']] = flow['status'] + '/' + str(flow.get('stage'))
                if flow['status'] == 'awaiting_plan':
                    report['plans'][node['id']] = flow['plan']
                    flows.plan(flow['id'], dict(revision=flow['plan_revision'], text=flow['plan'], approve=True))
                    say(event='plan approved', node=node['id'], characters=len(flow['plan']))
                    (project / 'task-reports').mkdir(exist_ok=True)   # what the app does when a report is opened meanwhile
                    (project / 'task-reports' / 'progress.html').write_text('<p>saved while the sub-tasks run</p>')
                elif flow['status'] == 'paused' and flow.get('unverified_pending'):
                    pending = flow['unverified_pending']
                    for item in pending['result']['unverified']:
                        report['asked'].append(dict(node=node['id'], stage=flow['stage'], **item))
                        say(event='asked the user', node=node['id'], stage=flow['stage'], item=item['item'])
                    flows.confirm(flow['id'], dict(pending=pending['id'], items=[dict(result='ok', note='')] * len(pending['result']['unverified'])))
                elif flow['status'] == 'paused' and flow.get('restart_code') and report['resumed'].count(node['id']) < 1:
                    report['resumed'].append(node['id'])   # rejected twice: the user reads why and lets it try again
                    say(event='resumed after a rejection', node=node['id'], stage=flow['stage'], feedback=str(flow.get('feedback'))[:400])
                    flows.resume(flow['id'], {})
                elif flow['status'] in ('paused', 'failed', 'needs_model', 'needs_review', 'cancelled'):
                    report['problems'].append(dict(node=node['id'], status=flow['status'], stage=flow.get('stage'), error=flow.get('error')))
                    raise SystemExit('sub-task stopped: ' + json.dumps(report['problems'][-1], ensure_ascii=False))
            with store.connect() as db:
                busy = {row[0] for row in db.execute("SELECT task_id FROM workspace_runs WHERE status='running'")}
            parallel = parallel or len(busy) > 1
            if (state['status'], stages) != last:
                last = (state['status'], stages)
                say(graph=state['status'], nodes=stages, error=state.get('error'))
            if state['status'] not in ('running', 'validating', 'reviewing'):
                break
            time.sleep(1)
        report.update(status=state['status'], error=state.get('error'), parallel=parallel, used_seconds=round(graphs.used_seconds(state)), wall_seconds=round(time.monotonic() - started))
        if state['status'] == 'awaiting_apply':
            report['untouched_before_apply'] = sorted(p.name for p in project.iterdir() if p.name not in ('.git', '.gitignore')) == ['AGENTS.md', 'README.md', 'task-reports']
            report['waiting'] = [item['title'] for item in overview.overview(store)['attention']]
            report['notifications'] = sorted(key.split(':')[0] for key in notifications.waiting(store))
            report['review'] = state.get('review')
            applied = graphs.apply(graph['id'], graphs.diff(graph['id'])['digest'])
            report['notifications_after'] = sorted(key.split(':')[0] for key in notifications.waiting(store))
            report.update(status=applied['status'], error=applied.get('error'), waiting_after=[item['title'] for item in overview.overview(store)['attention']],
                          children={node['id']: w.detail(store, node['flow_id'])['status'] for node in applied['nodes']},
                          projects=[b['name'] for b in overview.classify(store.boards()) if b['kind'] == 'project'])
            judged = subprocess.run([sys.executable, '-c', JUDGE], cwd=project, capture_output=True, text=True)
            report.update(judge=judged.returncode == 0, judge_output=judged.stderr[-3000:], files=sorted(str(p.relative_to(project)) for p in project.rglob('*') if p.is_file() and '.git' not in p.parts and '__pycache__' not in p.parts))
    except SystemExit as exc:
        report.update(status='stopped', error=str(exc))
    finally:
        with store.connect() as db:
            report['runs'] = [dict(row) for row in db.execute('''SELECT t.title,r.role,r.tool,r.status,r.error,ROUND((julianday(r.finished_at)-julianday(r.created_at))*86400) AS seconds
                FROM workspace_runs r JOIN collaboration_tasks t ON t.id=r.task_id ORDER BY r.created_at''')]
        graphs.stop(); flows.stop(); runner.stop()
    report['passed'] = (report.get('status') == 'applied' and bool(report.get('judge')) and report['untouched_before_apply'] and parallel
                        and report['waiting'] == ['단어 빈도 도구'] and report['waiting_after'] == [] and set(report['children'].values()) == {'applied'}
                        and report['notifications'] == ['graph'] and not report['notifications_after']
                        and report['review']['approved'] is True and bool(report['review']['summary'].strip())
                        and report['projects'] == ['단어 빈도 도구'])
    output = Path(__file__).resolve().parents[1] / '.local' / 'real-graph-project-check.json'
    output.write_text(json.dumps(report, indent=1, ensure_ascii=False))
    say(passed=report['passed'], status=report.get('status'), judge=report.get('judge'), report=str(output))
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

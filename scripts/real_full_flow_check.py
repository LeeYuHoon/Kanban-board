"""Real end-to-end acceptance: preparation → design → approval → code → validation →
parallel test/review → diff → apply, on a temporary Git repository only.

May consume model quota when --tool is claude or codex. Ollama runs locally.
Nothing outside the temporary directory is modified.
"""
import argparse
import copy
import json
from pathlib import Path
import sys
import tempfile
import time
import uuid
sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kanban import collaboration as c, executions as runs, policies, workflows
from kanban.model_catalog import ollama_models
from kanban.store import Store

ORIGINAL = 'def add(a, b):\n    return a - b\n'


def catalog_for(tool, model):
    if tool == 'ollama':
        catalog = ollama_models()
        selected = next((m for m in catalog['models'] if m['value'] == model), None)
        if not selected:
            raise SystemExit('Ollama model not installed: ' + model)
        effort = 'off' if 'off' in selected['efforts'] else selected['efforts'][0]
        snapshot = {'tools': {'ollama': catalog}}
    else:
        effort = 'medium'
        snapshot = {'tools': {name: {'models': [{'value': '', 'efforts': ['medium']}]} for name in ('claude', 'codex')}}

    class Catalog:
        def snapshot(self):
            return snapshot
    return Catalog(), effort


def member_report(store, member):
    item = dict(status=member['status'], approved=(member.get('result') or {}).get('approved'))
    try:
        run = runs.detail(store, member['run_id'])
    except (ValueError, KeyError):
        return item
    item.update(run_status=run['status'], exit_code=run.get('exit_code'), failure_kind=run.get('failure_kind'), error=run.get('error'))
    if run['status'] != 'succeeded':
        events = runs.output(store, run['id'])['events']
        item['output_tail'] = ''.join(e['text'] for e in events)[-1500:]
    return item


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--tool', default='ollama', choices=('ollama', 'claude', 'codex'))
    parser.add_argument('--model', default='qwen3:4b')
    parser.add_argument('--reviewers', type=int, default=2, help='members for test and review (1-4)')
    parser.add_argument('--timeout', type=int, default=1500)
    parser.add_argument('--revise', default='', help='after verification, request this change once and require re-verification before apply')
    options = parser.parse_args()
    model = options.model if options.tool == 'ollama' else ''
    catalog, effort = catalog_for(options.tool, model)
    report = dict(tool=options.tool, model=model or 'default', reviewers=options.reviewers, actual_models=True,
                  transitions=[], checks={})
    with tempfile.TemporaryDirectory(prefix='kanban-full-flow-') as folder:
        root = Path(folder); project = root / 'project'; project.mkdir()
        (project / 'calc.py').write_text(ORIGINAL)
        (project / 'test_calc.py').write_text(
            'import unittest\nfrom calc import add\n\n\nclass AddTest(unittest.TestCase):\n'
            '    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n        self.assertEqual(add(-1, 1), 0)\n')
        (project / 'AGENTS.md').write_text('Only modify calc.py. Never modify test_calc.py. Do not commit, push or use the network.\n')
        for args in (('init', '-q'), ('config', 'user.name', 'QA'), ('config', 'user.email', 'qa@example.invalid'),
                     ('add', '.'), ('commit', '-qm', 'fixture')):
            runs.git(project, *args)
        store = Store(root / 'state/db.sqlite3')
        board = store.create_board('Full flow acceptance', str(project))
        draft = policies.preview(store, board['id'])
        policies.approve(store, dict(draft_id=draft['id'], body=draft['body'], acknowledged=True))
        member = dict(tool=options.tool, model=model, effort=effort)
        roles = {role: copy.deepcopy(member) for role in c.ROLES}
        for role in ('test', 'review'):
            if options.reviewers > 1:
                roles[role]['additional'] = [copy.deepcopy(member) for _ in range(options.reviewers - 1)]
        task = c.create(store, dict(id=uuid.uuid4().hex, board_id=board['id'], title='Fix add',
                                    goal='calc.py의 add 함수가 두 수의 합을 반환하도록 고치세요. test_calc.py는 수정하지 마세요. '
                                         'test·review 단계에서는 읽기 전용으로 목표 충족 여부를 판단하고 요청된 JSON 형식으로 답하세요.',
                                    roles=roles))
        runner = runs.Manager(store, catalog)
        runner.configure(dict(parallelism=max(1, min(options.reviewers, 4))))
        engine = workflows.Engine(store, runner)
        started = time.monotonic(); last = None; peak = 0
        try:
            flow = engine.create(task['id'], dict(id=uuid.uuid4().hex, revision=task['revision'], preparation=True,
                                                  validation=['python3', '-m', 'unittest', 'test_calc'], max_retries=1,
                                                  max_runs=20, max_seconds=min(7200, options.timeout)))
            while time.monotonic() - started < options.timeout:
                engine.tick(flow['id']); flow = workflows.detail(store, flow['id'])
                with store.connect() as db:
                    peak = max(peak, db.execute("SELECT count(*) FROM workspace_runs WHERE flow_id=? AND status IN ('preparing','running')", (flow['id'],)).fetchone()[0])
                marker = (flow['stage'], flow['status'])
                if marker != last:
                    item = dict(stage=marker[0], status=marker[1], at=round(time.monotonic() - started, 1))
                    if flow.get('error'):
                        item['error'] = flow['error'][:300]
                    report['transitions'].append(item); print(json.dumps(item, ensure_ascii=False), flush=True); last = marker
                if flow['status'] == 'awaiting_plan':
                    report['checks']['preparation_recorded'] = bool(flow.get('preparation', {}).get('roles'))
                    report['preparation_roles'] = [r.get('id') for r in flow.get('preparation', {}).get('roles', [])]
                    report['checks']['original_unchanged_before_approval'] = (project / 'calc.py').read_text() == ORIGINAL
                    with store.connect() as db:
                        report['checks']['no_code_run_before_approval'] = not db.execute(
                            "SELECT 1 FROM workspace_runs WHERE flow_id=? AND role IN ('code','test','review')", (flow['id'],)).fetchone()
                    flow = engine.plan(flow['id'], dict(revision=flow['plan_revision'], text=flow['plan'], approve=True))
                    continue
                if flow['status'] not in workflows.ACTIVE:
                    break
                time.sleep(.3)
            report.update(status=flow['status'], stage=flow['stage'], error=flow.get('error'), peak_concurrent=peak,
                          elapsed=round(time.monotonic() - started, 1), attempts=[a['stage'] for a in flow['attempts']])
            if options.revise and flow['status'] == 'awaiting_approval':
                # The user asks for a change after verification: nothing may be applied until it is verified again.
                first = engine.diff(flow['id'])['digest']; seen = len(flow['attempts'])
                flow = engine.revise(flow['id'], dict(feedback=options.revise))
                report['checks']['revision_blocks_apply'] = flow['status'] == 'running' and flow['verified_digest'] is None
                while time.monotonic() - started < options.timeout:
                    engine.tick(flow['id']); flow = workflows.detail(store, flow['id'])
                    marker = (flow['stage'], flow['status'])
                    if marker != last:
                        item = dict(stage=marker[0], status=marker[1], at=round(time.monotonic() - started, 1), after_revision=True)
                        if flow.get('error'):
                            item['error'] = flow['error'][:300]
                        report['transitions'].append(item); print(json.dumps(item, ensure_ascii=False), flush=True); last = marker
                    if flow['status'] not in workflows.ACTIVE:
                        break
                    time.sleep(.3)
                later = [a['stage'] for a in flow['attempts'][seen:]]
                report['revision'] = dict(request=options.revise, stages=later, status=flow['status'], error=flow.get('error'))
                report['checks']['revision_reverified'] = (flow['status'] == 'awaiting_approval' and later[:1] == ['code']
                                                           and 'validate' in later and later[-1:] == ['review'])
                report['checks']['original_unchanged_during_revision'] = (project / 'calc.py').read_text() == ORIGINAL
                if flow['status'] == 'awaiting_approval':
                    report['revision']['digest_changed'] = engine.diff(flow['id'])['digest'] != first
                report.update(status=flow['status'], stage=flow['stage'], error=flow.get('error'),
                              elapsed=round(time.monotonic() - started, 1), attempts=[a['stage'] for a in flow['attempts']])
            groups = [*flow.get('review_history', []), *([flow['parallel_group']] if flow.get('parallel_group') else [])]
            report['groups'] = [dict(stage=g['stage'], round=g['round'], result=g.get('result'),
                                     members=[member_report(store, m) for m in g['members']])
                                for g in groups]
            if flow['status'] != 'awaiting_approval' and flow.get('current_run'):
                report['current_run'] = member_report(store, dict(run_id=flow['current_run'], status='', result=None))
            if flow['status'] == 'awaiting_approval':
                report['checks']['original_unchanged_before_apply'] = (project / 'calc.py').read_text() == ORIGINAL
                diff = engine.diff(flow['id'])
                report['diff'] = diff['patch'][:4000]
                report['checks']['diff_touches_only_calc'] = all(
                    line[len('diff --git a/'):].split(' ')[0] == 'calc.py' for line in diff['patch'].splitlines() if line.startswith('diff --git '))
                flow = engine.apply(flow['id'], dict(digest=diff['digest']))
                report['status'] = flow['status']
                import subprocess
                check = subprocess.run([sys.executable, '-m', 'unittest', 'test_calc'], cwd=project, capture_output=True, text=True)
                report['checks']['original_tests_pass_after_apply'] = check.returncode == 0
                report['checks']['tests_file_unchanged'] = runs.git(project, 'diff', 'HEAD', '--', 'test_calc.py') == ''
        finally:
            engine.stop(); runner.stop()
    report['passed'] = report.get('status') == 'applied' and all(report['checks'].values()) and len(report['checks']) >= 7
    name = 'real-full-flow-check-' + options.tool + ('-revise' if options.revise else '') + '.json'
    target = Path(__file__).resolve().parents[1] / '.local' / name
    target.parent.mkdir(exist_ok=True); target.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(dict(passed=report['passed'], status=report.get('status'), checks=report['checks'], report=str(target)), ensure_ascii=False), flush=True)
    return 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

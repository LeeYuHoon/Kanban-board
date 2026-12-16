"""Real mixed-host acceptance: Claude Code and Codex work on one small temporary project.

    design (Claude) -> my approval -> implementation (Codex) -> validation command -> test (Claude)
    -> independent review (Codex) -> revision request, implementer switched to Claude
    -> validation -> test -> review -> explicit apply

While the task runs, a new version of the common rules is approved; the task must keep the
version it was pinned to, and a task started afterwards must use the new one.

This calls the installed `claude` and `codex` CLIs and consumes their quota. It only touches a
temporary directory: a temporary database and a temporary Git repository. It prints no credentials
and stores no model output except short error messages. A quota or authentication failure is
reported as a blocker (exit code 2); nothing is retried around it.

    python3 scripts/real_mixed_flow_check.py [--scenario-seconds 900] [--effort low]
"""
import argparse
import json
import subprocess
import sys
import tempfile
import time
import uuid
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from kanban import collaboration as c, executions as runs, model_catalog, policies, workflows  # noqa: E402
from kanban.execution_evidence import task_evidence  # noqa: E402
from kanban.model_transport import executable  # noqa: E402
from kanban.store import Store  # noqa: E402

ORIGINAL = 'def add(a, b):\n    return a - b\n'
TESTS = ('import unittest\nfrom calc import add\n\n\nclass AddTest(unittest.TestCase):\n'
         '    def test_add(self):\n        self.assertEqual(add(2, 3), 5)\n        self.assertEqual(add(-1, 1), 0)\n')
RULES = ('# 프로젝트 규칙\n- calc.py만 수정한다. test_calc.py와 이 규칙 파일은 수정하지 않는다.\n'
         '- 커밋·푸시·네트워크 사용을 하지 않는다.\n- 답변은 한국어로 짧게 쓴다.\n')
ROLES = dict(plan='claude', code='codex', test='claude', review='codex')
BLOCKERS = ('quota', 'rate_limit', 'authentication')


def cli_version(tool):
    try:
        result = subprocess.run([executable(tool), '--version'], stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=10)
        return result.stdout.strip().splitlines()[0] if result.returncode == 0 and result.stdout.strip() else None
    except Exception:  # version text is informational only
        return None


def reported_model(store, run_id):
    """The model name the CLI itself printed for this run, if it printed one."""
    found = None
    with store.connect() as db:
        for row in db.execute("SELECT text FROM workspace_run_output WHERE run_id=? AND channel='stdout' ORDER BY seq LIMIT 400", (run_id,)):
            for line in row['text'].splitlines():
                try:
                    value = json.loads(line)
                except ValueError:
                    continue
                if not isinstance(value, dict):
                    continue
                if isinstance(value.get('model'), str):
                    found = found or value['model']
                message = value.get('message')
                if isinstance(message, dict) and isinstance(message.get('model'), str) and not message['model'].startswith('<'):
                    found = found or message['model']
                usage = value.get('modelUsage')
                if isinstance(usage, dict) and usage:
                    found = found or sorted(usage)[0]
    return found


def main():
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument('--scenario-seconds', type=int, default=900)
    parser.add_argument('--effort', default='low')
    parser.add_argument('--claude-model', default='', help='empty = the CLI default')
    parser.add_argument('--codex-model', default='', help='empty = the CLI default')
    options = parser.parse_args()
    report = dict(actual_models=True, stand_in=False, roles=ROLES, effort=options.effort, cli={}, catalog={}, transitions=[], checks={},
                  runs=[], blocker=None)
    started = time.monotonic()

    def note(**item):
        item['at'] = round(time.monotonic() - started, 1)
        report['transitions'].append(item)
        print(json.dumps(item, ensure_ascii=False), flush=True)

    with tempfile.TemporaryDirectory(prefix='kanban-mixed-flow-') as folder:
        root = Path(folder)
        project = root / 'project'
        project.mkdir()
        (project / 'calc.py').write_text(ORIGINAL)
        (project / 'test_calc.py').write_text(TESTS)
        (project / 'AGENTS.md').write_text(RULES)
        for args in (('init', '-q'), ('config', 'user.name', 'QA'), ('config', 'user.email', 'qa@example.invalid'),
                     ('add', '.'), ('commit', '-qm', 'fixture')):
            runs.git(project, *args)
        store = Store(root / 'state/db.sqlite3')
        board = store.create_board('Mixed flow acceptance', str(project))
        # Model names come from what the installed CLIs report; no inference request is made here.
        catalog = model_catalog.Catalog(store)
        catalog.refresh(force=True)
        if catalog.worker:
            catalog.worker.join(120)
        snapshot = catalog.snapshot()
        chosen = dict(claude=options.claude_model, codex=options.codex_model)
        efforts = {}
        for tool in ('claude', 'codex'):
            report['cli'][tool] = cli_version(tool)
            listed = snapshot['tools'][tool]
            entry = next((m for m in listed['models'] if m['value'] == chosen[tool]), None)
            report['catalog'][tool] = dict(selected=chosen[tool] or '(CLI default)', label=entry['label'] if entry else None,
                                           listed=[m['label'] for m in listed['models']], error=listed.get('error'))
            if not entry:
                report['blocker'] = tool + ': 모델 목록에서 선택한 모델을 찾지 못했습니다. ' + str(listed.get('error') or '')
                break
            efforts[tool] = options.effort if options.effort in entry['efforts'] else 'medium' if 'medium' in entry['efforts'] else entry['efforts'][0]
        report['effort_used'] = efforts
        if report['blocker']:
            return finish(report, started)
        first = policies.preview(store, board['id'])
        v1 = policies.approve(store, dict(draft_id=first['id'], body=first['body'], acknowledged=True))
        report['rules'] = dict(v1=dict(version=v1['version'], sha256=v1['sha256']))
        roles = {role: dict(tool=tool, model=chosen[tool], effort=efforts[tool]) for role, tool in ROLES.items()}
        task = c.create(store, dict(id=uuid.uuid4().hex, board_id=board['id'], title='add 함수 수정',
                                    goal='calc.py의 add 함수가 두 수의 합을 반환하도록 고치세요. test_calc.py는 수정하지 마세요. '
                                         '테스트·검수 단계에서는 읽기 전용으로 목표 충족 여부를 판단하고 요청된 JSON 형식으로만 답하세요.',
                                    roles=roles))
        runner = runs.Manager(store, catalog)
        engine = workflows.Engine(store, runner)
        flow = None
        try:
            flow = engine.create(task['id'], dict(id=uuid.uuid4().hex, revision=task['revision'], validation=['python3', '-m', 'unittest', 'test_calc'],
                                                  max_retries=1, max_runs=20, max_seconds=min(7200, options.scenario_seconds)))
            deadline = time.monotonic() + options.scenario_seconds
            last, revised, first_digest = None, False, None

            def drive(stop_when=None):
                nonlocal flow, last
                while time.monotonic() < deadline:
                    engine.tick(flow['id'])
                    flow = workflows.detail(store, flow['id'])
                    marker = (flow['stage'], flow['status'], flow.get('current_run'))
                    if marker != last:
                        current = runs.detail(store, flow['current_run']) if flow.get('current_run') else None
                        note(stage=flow['stage'], status=flow['status'], tool=current['tool'] if current else None,
                             **({'error': flow['error'][:300]} if flow.get('error') else {}))
                        last = marker
                    if flow['status'] not in workflows.ACTIVE or (stop_when and stop_when(flow)):
                        return
                    time.sleep(.5)
                note(stage=flow['stage'], status='timeout')

            drive()
            if flow['status'] == 'awaiting_plan':
                report['checks']['original_unchanged_before_approval'] = (project / 'calc.py').read_text() == ORIGINAL
                report['checks']['no_code_run_before_approval'] = not [x for x in runs.listing(store, task['id']) if x['role'] != 'plan']
                # A new version of the common rules is approved while this task is in flight.
                draft = policies.preview(store, board['id'])
                v2 = policies.approve(store, dict(draft_id=draft['id'], body=draft['body'] + '\n- (v2) 함수 위에 한 줄 설명 주석을 권장한다.\n', acknowledged=True))
                report['rules']['v2'] = dict(version=v2['version'], sha256=v2['sha256'])
                note(event='rules_v2_approved_during_task', version=v2['version'])
                flow = engine.plan(flow['id'], dict(revision=flow['plan_revision'], text=flow['plan'], approve=True))
                note(event='plan_approved', revision=flow['approved_plan_revision'])
                drive()
            if flow['status'] == 'awaiting_approval':
                report['checks']['original_unchanged_before_revision'] = (project / 'calc.py').read_text() == ORIGINAL
                first_digest = engine.diff(flow['id'])['digest']
                flow = engine.revise(flow['id'], dict(feedback="add 함수 바로 위에 '# 두 수의 합을 반환한다' 주석 한 줄을 추가하세요. 동작은 바꾸지 마세요."))
                engine.pause(flow['id'])
                flow = engine.resume(flow['id'], dict(assignment=dict(tool='claude', model=chosen['claude'], effort=efforts['claude'])))
                revised = True
                note(event='revision_requested_and_implementer_switched', code='codex -> claude')
                drive()
            report.update(status=flow['status'], stage=flow['stage'], error=flow.get('error'), attempts=[a['stage'] for a in flow['attempts']])
            evidence = task_evidence(store, task['id'])
            report['evidence'] = evidence
            for item in evidence['runs']:
                detail = runs.detail(store, item['id'])
                report['runs'].append(dict(role=item['role'], tool=item['tool'], status=item['status'], failure_kind=detail.get('failure_kind'),
                                           error=(detail.get('error') or '')[:200] or None,
                                           reported_model=reported_model(store, item['id']) if item['tool'] != 'validator' else None,
                                           policy_version=item['policy_version'], policy_check=item['policy_check'], delivery_check=item['delivery_check'],
                                           plan_check=item['plan_check'], workspace_check=item['workspace_check'], switched=item['switched']))
            kinds = [x['failure_kind'] for x in report['runs'] if x['failure_kind'] in BLOCKERS]
            if kinds or flow['status'] == 'needs_model':
                report['blocker'] = '실제 CLI가 ' + ', '.join(sorted(set(kinds)) or ['한도']) + ' 오류를 반환했습니다. 우회하지 않고 중단했습니다.'
            models = [x for x in evidence['runs'] if x['tool'] != 'validator']
            checks = report['checks']
            checks['both_hosts_ran'] = evidence['summary']['tools'] == ['claude', 'codex']
            checks['every_run_pinned_to_v1'] = bool(evidence['runs']) and {(x['policy_version'], x['policy_sha256'], x['policy_check']) for x in evidence['runs']} == {(v1['version'], v1['sha256'], 'match')}
            checks['rules_delivered_to_every_model_run'] = bool(models) and all(x['delivery_check'] == 'delivered' for x in models)
            checks['task_stays_on_v1_after_v2'] = evidence['policy']['state'] == 'pinned_older' and evidence['policy']['pinned']['version'] == 1
            checks['approved_plan_reached_later_runs'] = evidence['summary']['plan_consistent'] is True
            checks['one_worktree_across_hosts'] = evidence['summary']['workspace_consistent'] is True and len({x['workspace_key'] for x in evidence['runs']}) == 1
            checks['host_switches_recorded'] = evidence['summary']['switches'] >= 3
            checks['revision_reverified'] = revised and flow['status'] == 'awaiting_approval' and report['attempts'][-4:] == ['code', 'validate', 'test', 'review']
            codes = [x for x in models if x['role'] == 'code']
            checks['implementer_switched_codex_to_claude'] = [x['tool'] for x in codes][:1] == ['codex'] and [x['tool'] for x in codes][-1:] == ['claude'] and len(codes) >= 2
            if flow['status'] == 'awaiting_approval':
                checks['original_unchanged_before_apply'] = (project / 'calc.py').read_text() == ORIGINAL
                diff = engine.diff(flow['id'])
                report['diff'] = diff['patch'][:3000]
                checks['revision_changed_the_verified_code'] = diff['digest'] != first_digest
                checks['diff_touches_only_calc'] = all(line[len('diff --git a/'):].split(' ')[0] == 'calc.py'
                                                       for line in diff['patch'].splitlines() if line.startswith('diff --git '))
                try:
                    engine.apply(flow['id'], dict(digest=first_digest))
                    checks['stale_digest_rejected'] = False
                except (ValueError, c.Conflict):
                    checks['stale_digest_rejected'] = True
                flow = engine.apply(flow['id'], dict(digest=diff['digest']))
                report['status'] = flow['status']
                note(event='applied', status=flow['status'])
                verify = subprocess.run([sys.executable, '-m', 'unittest', 'test_calc'], cwd=project, capture_output=True, text=True)
                checks['original_tests_pass_after_apply'] = verify.returncode == 0
                checks['test_and_rule_files_unchanged'] = runs.git(project, 'diff', 'HEAD', '--', 'test_calc.py', 'AGENTS.md') == ''
            # A task started after the rules changed uses the new version (one short read-only question).
            if not report['blocker'] and 'v2' in report['rules'] and time.monotonic() - started < options.scenario_seconds * 2 - 120:
                later = c.create(store, dict(id=uuid.uuid4().hex, board_id=board['id'], title='규칙 버전 확인', goal='calc.py가 무엇을 하는지 한 문장으로 답하세요.', roles=roles))
                run = runner.start(later['id'], dict(id=uuid.uuid4().hex, role='plan', revision=later['revision'], mode='read-only',
                                                     assignment=dict(tool='codex', model=chosen['codex'], effort=efforts['codex']),
                                                     instruction='파일을 수정하지 말고 한 문장으로만 답하세요.'))
                limit = time.monotonic() + 240
                while time.monotonic() < limit and runs.detail(store, run['id'])['status'] in runs.ACTIVE:
                    time.sleep(.5)
                done = runs.detail(store, run['id'])
                newer = task_evidence(store, later['id'])
                note(event='new_task_run', status=done['status'], tool='codex', policy_version=newer['runs'][0]['policy_version'])
                report['new_task'] = dict(status=done['status'], failure_kind=done.get('failure_kind'), policy_version=newer['runs'][0]['policy_version'],
                                          policy_sha256=newer['runs'][0]['policy_sha256'], delivery_check=newer['runs'][0]['delivery_check'],
                                          state=newer['policy']['state'], reported_model=reported_model(store, run['id']))
                checks['new_task_uses_v2'] = (done['status'] == 'succeeded' and newer['runs'][0]['policy_sha256'] == report['rules']['v2']['sha256']
                                              and newer['runs'][0]['delivery_check'] == 'delivered' and newer['policy']['state'] == 'pinned_current')
                checks['earlier_task_still_v1'] = task_evidence(store, task['id'])['policy']['pinned']['sha256'] == v1['sha256']
                if done.get('failure_kind') in BLOCKERS:
                    report['blocker'] = '새 작업 실행에서 ' + done['failure_kind'] + ' 오류를 받았습니다.'
        finally:
            if flow and workflows.detail(store, flow['id'])['status'] in (*workflows.ACTIVE, 'paused', 'needs_model', 'awaiting_plan', 'awaiting_approval'):
                try:
                    engine.pause(flow['id'], cancel=True)
                except (ValueError, c.Conflict):
                    pass
            engine.stop()
            runner.stop()
    return finish(report, started)


def finish(report, started):
    report['elapsed'] = round(time.monotonic() - started, 1)
    required = ('both_hosts_ran', 'every_run_pinned_to_v1', 'rules_delivered_to_every_model_run', 'task_stays_on_v1_after_v2',
                'approved_plan_reached_later_runs', 'one_worktree_across_hosts', 'host_switches_recorded', 'revision_reverified',
                'implementer_switched_codex_to_claude', 'original_unchanged_before_approval', 'no_code_run_before_approval',
                'original_unchanged_before_apply', 'stale_digest_rejected', 'original_tests_pass_after_apply',
                'test_and_rule_files_unchanged', 'new_task_uses_v2', 'earlier_task_still_v1')
    report['missing_checks'] = [name for name in required if name not in report['checks']]
    report['passed'] = (not report['blocker'] and report.get('status') == 'applied' and not report['missing_checks']
                        and all(report['checks'].values()))
    target = Path(__file__).resolve().parents[1] / '.local' / 'real-mixed-flow-check.json'
    target.parent.mkdir(exist_ok=True)
    target.write_text(json.dumps(report, ensure_ascii=False, indent=2))
    print(json.dumps(dict(passed=report['passed'], status=report.get('status'), blocker=report['blocker'], checks=report['checks'],
                          missing_checks=report['missing_checks'], elapsed=report['elapsed'], report=str(target)), ensure_ascii=False), flush=True)
    return 2 if report['blocker'] else 0 if report['passed'] else 1


if __name__ == '__main__':
    raise SystemExit(main())

"""Per-task evidence that every run used the same pinned rules, the approved plan and one worktree.

Read-only. It compares stored records (run snapshots, the worker's delivery record, flow plan
versions, parent links); it never calls a model and never returns rule, prompt or handoff text —
only versions and digests.

What this can and cannot show: the rules reached each host unchanged, and the listed guards are
enforced by code. Whether a model followed every sentence of the rule text is not proven here.
"""
import hashlib
import json

from . import collaboration as c, policies
from .policy_import import digest

ENFORCEMENT = (
    ('pinned_rules', '작업에 고정한 규칙 버전·해시를 모든 실행이 그대로 받습니다. 해시가 맞지 않으면 실행하지 않습니다.'),
    ('plan_gate', '계획을 승인하기 전에는 구현을 시작하지 않습니다. 이 확인은 생략할 수 없습니다.'),
    ('workspace_only', '변경은 별도 작업본에서만 합니다. 원본은 반영 전까지 그대로입니다.'),
    ('read_only_roles', '설계·테스트·검수는 쓰기 권한 없이 실행하고, 그 단계에서 작업본이 바뀌면 중단합니다.'),
    ('protected_tests', '구현 단계가 기존 테스트·검증 설정 파일을 바꾸면 중단합니다.'),
    ('protected_rules', '구현 단계가 규칙 파일을 바꾸거나 새로 만들면 중단합니다.'),
    ('validation_network', '검증 명령은 네트워크 없이 실행합니다.'),
    ('verified_digest', '검증·검수한 코드와 정확히 같은 변경만 반영할 수 있습니다.'),
    ('manual_apply', '원본 반영은 사용자가 변경을 확인한 뒤 직접 실행합니다.'),
)
ADVISORY = ('규칙 본문은 모든 담당에게 같은 내용으로 전달되는 지침입니다. 위 항목은 코드로 강제하지만, '
            '본문의 문장 하나하나를 모델이 지켰는지는 자동으로 증명하지 않습니다.')


def _sha(text):
    return hashlib.sha256((text or '').encode()).hexdigest()


def _load(value):
    try:
        loaded = json.loads(value or '{}')
    except ValueError:
        return {}
    return loaded if isinstance(loaded, dict) else {}


LISTED = 200  # runs returned in detail; the summary always covers every run of the task


def _verdict(checks, good, bad, skip=()):
    """False if any run disagrees; None if none disagrees but some run that should have a record
    has none (or there is nothing to judge); True only when every such run is confirmed."""
    checks = [check for check in checks if check not in skip]
    if any(check in bad for check in checks):
        return False
    if not checks or any(check not in good for check in checks):
        return None
    return True


def task_evidence(store, task_id):
    task = c.detail(store, task_id)
    pinned = policies.snapshot(store, task_id)
    latest = policies.current(store, task['board_id'])
    with store.connect() as db:
        rows = [dict(row) for row in db.execute('SELECT * FROM workspace_runs WHERE task_id=? ORDER BY created_at,rowid', (task_id,))]
        flows = {row['id']: json.loads(row['document']) for row in db.execute(
            'SELECT id,document FROM workspace_flows WHERE task_id=? ORDER BY updated_at', (task_id,))}
    by_id = {row['id']: row for row in rows}
    attempts = {entry['run_id']: (flow, entry) for flow in flows.values() for entry in flow.get('attempts', [])}
    runs = []
    for row in rows:
        snapshot, delivery = _load(row.get('policy_snapshot')), _load(row.get('delivery'))
        if not snapshot:
            policy_check = 'missing'
        elif (pinned and snapshot.get('version') == pinned['version'] and snapshot.get('sha256') == pinned['sha256']
              and digest(snapshot.get('body', '')) == snapshot.get('sha256')):
            policy_check = 'match'
        else:
            policy_check = 'mismatch'
        if row['tool'] == 'validator':
            delivery_check = 'not_applicable'
        elif not delivery:
            delivery_check = 'not_recorded'
        elif delivery.get('policy_version') != snapshot.get('version') or delivery.get('policy_sha256') != snapshot.get('sha256'):
            delivery_check = 'mismatch'
        elif not snapshot.get('body'):
            delivery_check = 'no_rules' if delivery.get('sent_at') else 'not_sent'
        elif delivery.get('policy_in_prompt') is not True:
            delivery_check = 'mismatch'
        else:  # prepared is not delivered: the whole prompt must have been written to the CLI
            delivery_check = 'delivered' if delivery.get('sent_at') else 'not_sent'
        flow, entry = attempts.get(row['id'], (flows.get(row.get('flow_id')), None))
        plan_revision = plan_sha = None
        if not flow or row['tool'] == 'validator':
            plan_check = 'not_applicable'
        else:
            approved = flow.get('approved_plan_revision')
            versions = {item['revision']: item['text'] for item in flow.get('plan_versions', [])}
            handoff = row.get('handoff') or ''
            if entry and entry.get('plan_revision'):
                plan_revision, plan_sha = entry['plan_revision'], entry.get('plan_sha256')
            else:  # parallel members and older runs: find which saved plan version the handoff carries
                carried = [revision for revision, text in versions.items() if text and text in handoff]
                if carried:
                    plan_revision = max(carried)
                    plan_sha = _sha(versions[plan_revision])
            stage = entry['stage'] if entry else row['role']
            if stage in ('preparation', 'plan') or not approved or (plan_revision is None and not versions):
                plan_check = 'before_approval'
            elif plan_revision == approved and versions.get(approved) and versions[approved] in handoff:
                plan_check = 'approved_plan_delivered'
            else:
                plan_check = 'not_delivered'
        parent = by_id.get(row.get('parent_run'))
        if row['mode'] != 'worktree':
            workspace_check = 'read_only'
        elif not parent or parent['mode'] != 'worktree' or not parent.get('workspace'):
            workspace_check = 'root'
        elif (row.get('workspace_key') == (parent.get('workspace_key') or parent['id']) and row.get('workspace') == parent.get('workspace')
              and row.get('base_commit') == parent.get('base_commit')):
            workspace_check = 'continued'
        elif not row.get('workspace'):
            workspace_check = 'root' if row['status'] in ('preparing',) else 'broken'
        else:
            workspace_check = 'broken'
        previous = parent if parent and parent['tool'] != 'validator' else None
        if parent and parent['tool'] == 'validator':  # the hand-off that matters is from the last model run
            cursor = parent
            while cursor and cursor['tool'] == 'validator':
                cursor = by_id.get(cursor.get('parent_run'))
            previous = cursor
        runs.append(dict(
            id=row['id'], role=row['role'], tool=row['tool'], model=row['model'], effort=row['effort'], status=row['status'],
            created_at=row['created_at'], flow_id=row.get('flow_id'), mode=row['mode'],
            access='write' if row['mode'] == 'worktree' and row.get('write_allowed', 1) else 'read',
            policy_version=snapshot.get('version'), policy_sha256=snapshot.get('sha256'), policy_check=policy_check,
            delivery_check=delivery_check, prompt_sha256=delivery.get('prompt_sha256'), handoff_sha256=_sha(row.get('handoff')),
            plan_revision=plan_revision, plan_sha256=plan_sha, plan_check=plan_check,
            parent_run=row.get('parent_run'), workspace_key=row.get('workspace_key') or row['id'], workspace_check=workspace_check,
            handoff_from=dict(run=previous['id'], tool=previous['tool'], model=previous['model']) if previous else None,
            switched=bool(previous and row['tool'] != 'validator' and previous['tool'] != row['tool'])))
    if not pinned:
        state = 'not_pinned'
    elif not pinned.get('body'):
        state = 'no_rules'
    else:
        state = 'pinned_current' if latest and latest['version'] == pinned['version'] and latest['sha256'] == pinned['sha256'] else 'pinned_older'
    models = [run for run in runs if run['tool'] != 'validator']
    return dict(
        task_id=task_id,
        policy=dict(pinned=dict(version=pinned['version'], sha256=pinned['sha256'], approved_at=pinned.get('approved_at'),
                                sources=[source['path'] for source in pinned.get('sources', [])]) if pinned else None,
                    latest=dict(version=latest['version'], sha256=latest['sha256']) if latest else None, state=state),
        hard_policy=(pinned or {}).get('hard_policy') or policies.HARD_POLICY.copy(),
        enforcement=dict(deterministic=[dict(id=key, label=label) for key, label in ENFORCEMENT], advisory=ADVISORY),
        runs=runs[-LISTED:], runs_total=len(runs), complete=len(runs) <= LISTED,
        flows=[dict(id=flow['id'], status=flow['status'], stage=flow.get('stage'), plan_revision=flow.get('plan_revision'),
                    approved_plan_revision=flow.get('approved_plan_revision'),
                    plan_sha256=_sha(flow['plan']) if flow.get('approved_plan_revision') and flow.get('plan') else None,
                    revisions=len(flow.get('revisions', []))) for flow in flows.values()],
        summary=dict(runs=len(runs), tools=sorted({run['tool'] for run in models}), switches=sum(run['switched'] for run in runs),
                     policy_consistent=_verdict([run['policy_check'] for run in runs], ('match',), ('mismatch',)),
                     delivery_consistent=_verdict([run['delivery_check'] for run in runs], ('delivered', 'no_rules'), ('mismatch',),
                                                  skip=('not_applicable',)),
                     plan_consistent=_verdict([run['plan_check'] for run in runs], ('approved_plan_delivered',), ('not_delivered',),
                                              skip=('not_applicable', 'before_approval')),
                     workspace_consistent=_verdict([run['workspace_check'] for run in runs], ('root', 'continued'), ('broken',),
                                                   skip=('read_only',))))

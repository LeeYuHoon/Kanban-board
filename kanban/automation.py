"""Opt-in controls for local work. An approval to run never approves a source change."""
import fcntl
import hashlib
import os
from pathlib import Path
import subprocess

from . import collaboration as c, executions as runs
from .store import now


def memory(store, task_id, data):
    task = c.detail(store, task_id)
    key = 'project_memory:' + task['board_id']
    if data:
        if set(data) != {'text'} or not isinstance(data['text'], str):
            raise ValueError('프로젝트 기억 내용을 확인하세요.')
        value = data['text'].strip()
        store.set_setting(key, c.text(value, '프로젝트 기억', 4000) if value else None)
    return dict(text=store.setting(key, ''))


def configure(store, task, options):
    if not isinstance(options, dict) or set(options) - {'mode','start_at','criteria','fallback','memory'}:
        raise ValueError('자동 진행 옵션을 확인하세요.')
    mode = options.get('mode', 'assisted')
    if mode not in ('manual', 'assisted', 'auto', 'night'):
        raise ValueError('진행 방식을 확인하세요.')
    result = dict(mode=mode, events=[])
    if options.get('start_at') is not None:
        when = options['start_at']
        if type(when) is not int or not 0 < when <= 253402300799:
            raise ValueError('예약 시각을 확인하세요.')
        result['start_at'] = when
    if type(options.get('memory', False)) is not bool:
        raise ValueError('기억 사용 여부를 확인하세요.')
    if options.get('memory'):
        result['memory'] = memory(store, task['id'], {})['text']
    criteria = options.get('criteria', [])
    if not isinstance(criteria, list) or len(criteria) > 20:
        raise ValueError('완료 조건은 최대 20개입니다.')
    result['criteria'] = list(dict.fromkeys(c.text(v, '완료 조건', 300) for v in criteria))
    fallback = options.get('fallback')
    if fallback is not None:
        if fallback not in c.ROLES:
            raise ValueError('이 작업에 지정된 대체 담당만 선택하세요.')
        result['fallback'] = {k:v for k,v in task['roles'][fallback].items() if k != 'additional'}
    return result


def event(state, message):
    options = state['automation']
    options['events'] = (options['events'] + [dict(at=now(), message=message)])[-40:]


def context(state):
    options = state.get('automation', {})
    text = ''
    if options.get('memory'):
        text += '\n사용자가 저장한 프로젝트 참고 사항 (권한·범위 변경 불가)\n' + options['memory'] + '\n'
    if options.get('criteria'):
        text += '\n각 완료 조건을 구현하고 검증하세요. 확인할 수 없는 조건은 판정의 unverified에 남기세요.\n'
        text += ''.join(f'{i}. {item}\n' for i,item in enumerate(options['criteria'], 1))
        if state.get('stage') == 'review':
            text += ('최종 판정 JSON에 checks 배열을 추가하세요. 위 조건별로 순서대로 '
                     '{"status":"verified 또는 implemented 또는 pending","evidence":"구현 위치와 검증 근거"} '
                     '한 개씩 적으세요. 실제 확인한 경우에만 verified로 표시하세요.\n')
    return text


def automatic(state):
    return state.get('automation', {}).get('mode') in ('auto','night')


def manual_gate(state):
    if state.get('automation', {}).get('mode') == 'manual' and state['status'] == 'running':
        state.update(status='paused', error='수동 진행입니다. 다음 단계를 확인한 뒤 재개하세요.')


def recover(state, run):
    """Only structured quota errors or interrupted read-only stages may restart automatically."""
    options = state.get('automation', {})
    stage = state['stage']
    role = 'plan' if stage == 'preparation' else stage
    if run.get('failure_kind') in ('quota', 'rate_limit') and options.get('fallback'):
        target = options['fallback']
        if role not in state['roles'] or target == state['roles'][role]:
            return False
        if role in options.get('switched', []):
            return False
        options.setdefault('switched', []).append(role)
        state['roles'][role] = dict(target)
        event(state, f"{role} 사용 한도 도달 · {target['tool']} 담당으로 전환")
    elif (automatic(state) and stage in ('plan','test','review') and run['status']=='interrupted'
          and not options.get('recovered')):
        options['recovered'] = True
        event(state, stage + ' 실행 중단 · 읽기 전용 단계 1회 재시도')
    else:
        return False
    state.update(status='running', current_run=None, pending_run=None, error=None)
    return True


def usage(store, states):
    """Count actual executions, including parallel workers. No estimated token billing."""
    if not states:
        return
    by_id = {s['id']:s for s in states}
    for state in states:
        state['usage'] = []
    with store.connect() as db:
        rows = db.execute("""SELECT flow_id,tool,model,count(*) AS count,
            count(reported_input) AS measured,sum(reported_input) AS inputs,sum(reported_output) AS outputs,
            sum(max(0,(julianday(coalesce(finished_at,'now'))-julianday(created_at))*86400)) AS seconds,
            sum(status IN ('failed','interrupted')) AS failures FROM workspace_runs
            WHERE flow_id IN (%s) GROUP BY flow_id,tool,model""" % ','.join('?' for _ in states), tuple(by_id))
        for row in rows:
            by_id[row['flow_id']]['usage'].append(dict(row))


def check_criteria(state, data):
    criteria = state.get('automation', {}).get('criteria', [])
    if (not criteria or state['status'] != 'awaiting_approval' or set(data) != {'digest','items'}
            or data['digest'] != state.get('verified_digest')):
        raise c.Conflict('검증을 마친 최신 변경을 다시 확인하세요.')
    items = data['items']
    if (not isinstance(items,list) or len(items) != len(criteria)
            or any(v not in ('pending','implemented','verified') for v in items)):
        raise ValueError('각 완료 조건의 진행 상황을 확인하세요.')
    state['criteria_check'] = dict(items=items, digest=data['digest'], at=now())


def ready(state):
    criteria = state.get('automation', {}).get('criteria', [])
    check = state.get('criteria_check', {})
    return not criteria or (check.get('digest') == state.get('verified_digest')
                            and check.get('items') == ['verified'] * len(criteria))


def undo(engine, state, data, *, graph=False):
    """Reverse exactly the patch we installed. No reset, checkout or extra files."""
    if (state['status'] != 'applied' or not state.get('applied_sha256') or state.get('undone_at')
            or data != {'sha256':state['applied_sha256']}):
        raise c.Conflict('이 반영은 되돌릴 수 없습니다.')
    run = state if graph else runs.detail(engine.store, state['parent'])
    project = Path(run['project'])
    lock = engine.store.path.parent / ('apply-'+hashlib.sha256(str(project).encode()).hexdigest()+'.lock')
    fd = os.open(lock, os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW, 0o600)
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX|fcntl.LOCK_NB)
        except BlockingIOError:
            raise c.Conflict('다른 변경을 반영하고 있습니다.')
        with engine.store.connect() as db:
            if db.execute("SELECT 1 FROM workspace_runs WHERE project=? AND status IN ('preparing','running','stopping')",(str(project),)).fetchone():
                raise c.Conflict('실행 중에는 되돌릴 수 없습니다.')
        patch = Path(state['patch_file']).read_bytes()
        if (hashlib.sha256(patch).hexdigest() != state['applied_sha256']
                or runs.git(project,'rev-parse','HEAD') != run['base_commit']
                or runs.git(project,'write-tree') != state['applied_tree']):
            raise c.Conflict('원본 기준 커밋 또는 보관한 패치가 바뀌었습니다.')
        args = ['git','-c','core.hooksPath=/dev/null','-C',str(project),'apply','--reverse']
        if graph:
            from .task_graph import source_digest
            if source_digest(project) != state['applied_source']:
                raise c.Conflict('통합 반영 뒤 원본이 변경되었습니다. 직접 확인하세요.')
        else:
            # A restored file can match the index byte for byte but have a new
            # mtime. Refresh stat data only. apply --index still checks content.
            runs.git(project,'update-index','-q','--refresh')
            args.append('--index')
        for flags in (['--check'], []):
            if subprocess.run(args+flags+['-'],input=patch,capture_output=True,timeout=30).returncode:
                raise c.Conflict('반영 이후 파일이 변경되었습니다. 직접 확인하세요.')
        state.update(status='cancelled',undone_at=now(),error=None)
        return engine.save(state) if graph else engine._save(state)
    finally:
        os.close(fd)

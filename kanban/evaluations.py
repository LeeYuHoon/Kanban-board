"""Compare completed trial workflows; promote only from durable, matched evidence."""
from datetime import datetime
import json
import uuid
from . import workflows, executions, collaboration, task_routing, policies, tool_registry, capabilities
from .store import now
from .workspace_artifacts import capture


def migrate(db):
    db.execute('CREATE TABLE IF NOT EXISTS tool_update_policies(name TEXT PRIMARY KEY,document TEXT NOT NULL)')
    db.execute('''CREATE TABLE IF NOT EXISTS tool_evaluations(id TEXT PRIMARY KEY,document TEXT NOT NULL,created_at TEXT NOT NULL)''')
    db.execute('''CREATE TABLE IF NOT EXISTS tool_channels(name TEXT PRIMARY KEY,current_release TEXT NOT NULL,
        previous_release TEXT,policy TEXT NOT NULL,updated_at TEXT NOT NULL)''')


def usage(store,attempts):
    total=0;known=True
    for _,run in attempts:
        if run['tool']=='validator':continue
        measured=False
        with store.connect() as db:rows=db.execute("SELECT text FROM workspace_run_output WHERE run_id=? AND channel='stdout' ORDER BY seq",(run['id'],)).fetchall()
        for row in rows:
            try:event=json.loads(row[0])
            except ValueError:continue
            if not isinstance(event,dict) or event.get('type') not in ('turn.completed','result'):continue
            data=event.get('usage',{})
            if not isinstance(data,dict):continue
            values=[data.get('input_tokens'),data.get('output_tokens')]
            if run['tool']=='claude':values.extend([data.get('cache_creation_input_tokens',0),data.get('cache_read_input_tokens',0)])
            if all(type(v) is int and v>=0 for v in values):total+=sum(values);measured=True
        if not measured:known=False
    return total if known else None


def evidence(store,flow_id,release_id):
    flow=workflows.detail(store,flow_id)
    task=collaboration.detail(store,flow['task_id'])
    manifest=task_routing.get(store,flow['task_id']) or {}
    selected=[s for s in manifest.get('selections',[]) if s['release_id']==release_id]
    if not selected or not manifest.get('trial'):raise ValueError('시험용으로 고정한 해당 도구를 사용한 협업이 아닙니다.')
    attempts=[(a['stage'],executions.detail(store,a['run_id'])) for a in flow['attempts']]
    if not attempts:raise ValueError('실행 근거가 없습니다.')
    finished=flow['status'] in ('awaiting_approval','applied') and flow.get('review',{}).get('approved') is True and not workflows.confirmed(flow)  # comparisons count only what the AI review passed on its own
    validations=[r for stage,r in attempts if stage=='validate']
    reviewed=[r for stage,r in attempts if stage=='review']
    used=[r for stage,r in attempts if stage==selected[0]['role'] and any(s.get('release_id')==release_id for s in json.loads(r.get('manifest_snapshot') or '{}').get('selections',[]))]
    valid=bool(finished and validations and validations[-1]['status']=='succeeded' and not workflows.no_tests(store,validations[-1]['id']) and reviewed and reviewed[-1]['status']=='succeeded' and used)
    if valid and capture(attempts[-1][1]['workspace'])['digest']!=flow.get('verified_digest'):raise ValueError('검증 이후 시험 작업본이 변경되었습니다.')
    elapsed=sum(max(0,(datetime.fromisoformat(r['finished_at'])-datetime.fromisoformat(r['created_at'])).total_seconds()) for _,r in attempts if r.get('finished_at'))
    policy=policies.snapshot(store,task['id']) or {}
    return dict(flow_id=flow_id,release_id=release_id,task_id=task['id'],goal=task['goal'],base_commit=attempts[0][1]['base_commit'],
        roles=flow['roles'],validation=flow['validation'],policy_sha256=policy.get('sha256'),
        valid=valid,retries=flow['retries'],seconds=elapsed,usage=usage(store,attempts),quality=1 if valid else 0,selection=selected[0])


def compare(store,data):
    if set(data)!={'baseline_flow','candidate_flow','baseline_release','candidate_release'} or data['baseline_flow']==data['candidate_flow']:raise ValueError('서로 다른 기준·후보 시험을 선택하세요.')
    baseline=evidence(store,data['baseline_flow'],data['baseline_release']);candidate=evidence(store,data['candidate_flow'],data['candidate_release'])
    matching=all(baseline[key]==candidate[key] for key in ('goal','base_commit','roles','validation','policy_sha256'))
    same_combo=baseline['selection']['combination']==candidate['selection']['combination']
    passed=matching and same_combo and baseline['valid'] and candidate['valid'] and candidate['retries']<=baseline['retries'] and candidate['seconds']<=max(1,baseline['seconds'])*1.5
    document=dict(id=uuid.uuid4().hex,baseline=baseline,candidate=candidate,passed=bool(passed),
        reason='동일 과제·기준점·규칙·담당·검증 조건에서 요구사항 통과, 수정 횟수 증가 없음, 시간 1.5배 이내' if passed else '동일 조건·검증 성공·수정 횟수·시간 기준을 충족하지 못했습니다.',
        automatic_eligible=bool(passed and candidate['usage'] is not None),limitation='공급자가 보고한 토큰 사용량으로 예산을 확인합니다. 실제 청구 금액 비교는 제공하지 않습니다.' if candidate['usage'] is not None else '사용량이 확인되지 않아 자동 승격하지 않습니다.',created_at=now())
    with store.connect() as db:db.execute('INSERT INTO tool_evaluations VALUES (?,?,?)',(document['id'],json.dumps(document,ensure_ascii=False),now()))
    metrics=dict(quality=candidate['quality'],seconds=candidate['seconds'])
    if candidate['usage'] is not None:metrics['cost']=candidate['usage']
    capabilities.record(store,data['candidate_release'],candidate['selection']['combination'],'task','passed' if candidate['valid'] else 'failed',json.dumps({'flow_id':candidate['flow_id'],'metrics':metrics},ensure_ascii=False))
    candidate_release=tool_registry.release(store,data['candidate_release'])
    with store.connect() as db:configured=db.execute('SELECT document FROM tool_update_policies WHERE name=?',(candidate_release['name'],)).fetchone()
    policy=json.loads(configured[0]) if configured else {}
    if passed and policy.get('automatic') and candidate['usage'] is not None and candidate['usage']<=policy['max_tokens'] and candidate_release['source']==policy['source']:
        try:document['promotion']=promote(store,dict(evaluation_id=document['id'],acknowledged=True))
        except (ValueError,collaboration.Conflict) as exc:document['promotion_error']=str(exc)
        with store.connect() as db:db.execute('UPDATE tool_evaluations SET document=? WHERE id=?',(json.dumps(document,ensure_ascii=False),document['id']))
    return document


def listing(store):
    with store.connect() as db:
        evaluations=[json.loads(r[0]) for r in db.execute('SELECT document FROM tool_evaluations ORDER BY rowid DESC LIMIT 100')]
        channels=[dict(r) for r in db.execute('SELECT * FROM tool_channels ORDER BY name')]
    return dict(evaluations=evaluations,channels=channels)


def promote(store,data):
    if set(data)!={'evaluation_id','acknowledged'} or data['acknowledged'] is not True:raise ValueError('비교 결과와 사용량 미확인 항목을 검토하세요.')
    with store.connect() as db:row=db.execute('SELECT document FROM tool_evaluations WHERE id=?',(data['evaluation_id'],)).fetchone()
    if not row:raise ValueError('비교 시험 결과가 없습니다.')
    comparison=json.loads(row[0])
    if not comparison['passed']:raise ValueError('실패한 후보는 승격할 수 없습니다.')
    for side in ('baseline','candidate'):
        fresh=evidence(store,comparison[side]['flow_id'],comparison[side]['release_id'])
        if not fresh['valid']:raise ValueError('시험 근거가 더 이상 유효하지 않습니다.')
    baseline=tool_registry.release(store,comparison['baseline']['release_id']);candidate=tool_registry.release(store,comparison['candidate']['release_id'])
    if baseline['id']==candidate['id'] or baseline['name']!=candidate['name']:raise ValueError('같은 도구의 다른 고정 버전만 업데이트할 수 있습니다.')
    if candidate['kind']!='skill':raise ValueError('문서형 스킬만 현재 복구 가능한 업데이트 대상입니다. 원격 MCP·일반 코드는 별도 검토하세요.')
    if any(baseline[key]!=candidate[key] for key in ('source','license','dependencies','hosts')) or not set(candidate['permissions'])<=set(baseline['permissions']):raise ValueError('출처·라이선스·의존성·지원 호스트 변경 또는 권한 확대는 자동 업데이트 대상이 아닙니다.')
    tool_registry.verify(store,candidate);tool_registry.verify(store,baseline)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        channel=db.execute('SELECT current_release FROM tool_channels WHERE name=?',(candidate['name'],)).fetchone()
        if channel and channel[0]!=baseline['id']:raise collaboration.Conflict('활성 버전이 바뀌었습니다. 현재 버전을 기준으로 다시 비교하세요.')
        if not db.execute('SELECT 1 FROM tool_installations WHERE release_id=? AND enabled=1',(baseline['id'],)).fetchone():raise ValueError('기준 버전이 설치되어 있지 않습니다.')
        for identifier,enabled in ((candidate['id'],1),(baseline['id'],0)):
            db.execute('INSERT INTO tool_installations VALUES (?,?,?) ON CONFLICT(release_id) DO UPDATE SET enabled=excluded.enabled,installed_at=excluded.installed_at',(identifier,enabled,now()))
        db.execute('INSERT INTO tool_channels VALUES (?,?,?,?,?) ON CONFLICT(name) DO UPDATE SET current_release=excluded.current_release,previous_release=excluded.previous_release,policy=excluded.policy,updated_at=excluded.updated_at',
            (candidate['name'],candidate['id'],baseline['id'],json.dumps({'automatic':False,'source':candidate['source'],'evaluation_id':comparison['id']}),now()))
    return dict(name=candidate['name'],current_release=candidate['id'],previous_release=baseline['id'])


def rollback(store,name):
    with store.connect() as db:row=db.execute('SELECT * FROM tool_channels WHERE name=?',(name,)).fetchone()
    if not row or not row['previous_release']:raise ValueError('복구할 이전 버전이 없습니다.')
    previous=tool_registry.release(store,row['previous_release']);tool_registry.verify(store,previous)
    with store.connect() as db:
        db.execute('BEGIN IMMEDIATE')
        latest=db.execute('SELECT current_release,previous_release FROM tool_channels WHERE name=?',(name,)).fetchone()
        if tuple(latest)!=(row['current_release'],row['previous_release']):raise collaboration.Conflict('도구 버전이 바뀌었습니다. 다시 확인하세요.')
        db.execute('UPDATE tool_installations SET enabled=0 WHERE release_id=?',(row['current_release'],))
        db.execute('UPDATE tool_installations SET enabled=1,installed_at=? WHERE release_id=?',(now(),row['previous_release']))
        db.execute('UPDATE tool_channels SET current_release=?,previous_release=NULL,updated_at=? WHERE name=?',(row['previous_release'],now(),name))
    return dict(name=name,current_release=row['previous_release'],restored=True)


def configure_updates(store,data):
    if set(data)!={'name','source','automatic','max_tokens'} or type(data['automatic']) is not bool or type(data['max_tokens']) is not int or not 1<=data['max_tokens']<=1000000:raise ValueError('자동 업데이트 출처·사용량 예산을 확인하세요.')
    if not isinstance(data['name'],str) or not isinstance(data['source'],str) or not data['name'] or not data['source'] or len(data['name'])>80 or len(data['source'])>500:raise ValueError('도구 이름과 허용 출처를 확인하세요.')
    with store.connect() as db:db.execute('INSERT INTO tool_update_policies VALUES (?,?) ON CONFLICT(name) DO UPDATE SET document=excluded.document',(data['name'],json.dumps(data,ensure_ascii=False)))
    return data


def options(store):
    with store.connect() as db:rows=db.execute('SELECT f.document,t.title,m.document manifest FROM workspace_flows f JOIN collaboration_tasks t ON t.id=f.task_id JOIN task_manifests m ON m.task_id=f.task_id ORDER BY f.updated_at DESC LIMIT 100').fetchall()
    results=[]
    for row in rows:
        flow=json.loads(row['document']);manifest=json.loads(row['manifest'])
        if not manifest.get('trial'):continue
        for selection in manifest['selections']:
            results.append(dict(flow_id=flow['id'],release_id=selection['release_id'],label=row['title']+' · '+selection['name']+' '+selection['version']+' · '+flow['status']))
    return results

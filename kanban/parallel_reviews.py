"""Durable, read-only review groups over one frozen workspace."""
import json
import uuid
from . import collaboration as c, executions as runs
from .workspace_artifacts import capture, answers


def parse(raw):
    text=raw.strip()
    if text.startswith('```'):text='\n'.join(text.splitlines()[1:-1])
    value=json.loads(text)
    if not isinstance(value,dict) or type(value.get('approved')) is not bool or not isinstance(value.get('summary'),str):
        raise ValueError('승인 여부와 판단 근거가 필요합니다.')
    findings=value.get('findings',[])
    if not isinstance(findings,list) or len(findings)>30:raise ValueError('지적 목록 형식을 확인하세요.')
    for finding in findings:
        if not isinstance(finding,dict) or any(not isinstance(finding.get(k),str) for k in ('title','file','severity','evidence','reproduction')):
            raise ValueError('지적에는 제목·파일·심각도·근거·재현 방법이 필요합니다.')
        if finding['severity'] not in ('critical','high','medium','low'):raise ValueError('지적 심각도를 확인하세요.')
        if any(len(finding[k])>6000 for k in ('title','file','evidence','reproduction')):raise ValueError('지적 본문이 너무 깁니다.')
    approved=value['approved'] and not any(f['severity'] in ('critical','high') for f in findings)
    return dict(approved=approved,summary=value['summary'][:6000],findings=findings)


def merge(members):
    findings={}
    for index,member in enumerate(members):
        for item in member['result']['findings']:
            key=(item['file'].strip(),item['title'].strip())
            if key not in findings:findings[key]=dict(item,reviewers=[],evidence_by_reviewer=[])
            order=('low','medium','high','critical')
            if order.index(item['severity'])>order.index(findings[key]['severity']):findings[key]['severity']=item['severity']
            findings[key]['reviewers'].append(index+1)
            findings[key]['evidence_by_reviewer'].append(dict(reviewer=index+1,evidence=item['evidence'],reproduction=item['reproduction']))
    approvals=[m['result']['approved'] for m in members]
    return dict(approved=all(approvals),disagreement=any(approvals) and not all(approvals),
                summary='\n'.join(str(i+1)+'. '+m['result']['summary'] for i,m in enumerate(members)),findings=list(findings.values()))


def stop(engine,state):
    group=state.get('parallel_group') or {}
    for member in group.get('members',[]):
        with engine.store.connect() as db:row=db.execute('SELECT status FROM workspace_runs WHERE id=?',(member['run_id'],)).fetchone()
        if row and row[0] in runs.ACTIVE:engine.runner.stop_run(member['run_id'])


def reset(engine,state):
    group=state.get('parallel_group')
    if not group:return
    for member in group['members']:
        with engine.store.connect() as db:row=db.execute('SELECT status FROM workspace_runs WHERE id=?',(member['run_id'],)).fetchone()
        if row and (row[0] in runs.ACTIVE or member['run_id'] in engine.runner.children):raise c.Conflict('병렬 담당들의 종료를 기다리세요.')
    state.setdefault('review_history',[]).append(group)
    state['parallel_group']=None


def tick(engine,state):
    group=state.get('parallel_group')
    if not group:
        parent=runs.detail(engine.store,state['parent'])
        digest=capture(parent['workspace'])['digest']
        if digest!=state.get('verified_digest'):raise ValueError('검증 이후 코드가 바뀌었습니다. 수정 단계부터 다시 검증하세요.')
        group=dict(id=uuid.uuid4().hex,stage=state['stage'],parent=state['parent'],digest=digest,round=0,
                   context=engine._context(state),members=[dict(assignment=a,run_id=uuid.uuid4().hex,status='pending') for a in c.members(state['roles'][state['stage']])])
        state['parallel_group']=group;engine._save(state)
    parent=runs.detail(engine.store,group['parent'])
    if capture(parent['workspace'])['digest']!=group['digest']:
        stop(engine,state);state.update(status='paused',restart_code=True,error='병렬 검수 중 코드가 변경되었습니다. 결과를 무효화하고 다시 검증하세요.');engine._save(state);return
    for index,member in enumerate(group['members']):
        with engine.store.connect() as db:exists=db.execute('SELECT id FROM workspace_runs WHERE id=?',(member['run_id'],)).fetchone()
        if not exists:
            with engine.store.connect() as db:count=db.execute('SELECT count(*) FROM workspace_runs WHERE flow_id=?',(state['id'],)).fetchone()[0]
            if count>=state.get('max_runs',12):
                stop(engine,state);state.update(status='paused',budget_exhausted=True,error='병렬 검수 실행 예산이 소진되었습니다.');engine._save(state);return
            context=group['context']+'\n독립 담당 '+str(index+1)+': 파일 수정 없이 같은 결과물을 검토하세요. 추측을 확인된 결함으로 표시하지 마세요.\n'
            context+='공통으로 목표·오류·회귀를 확인하고, 추가 집중 영역은 '+('요구사항 누락과 사용자 흐름','경계값과 동시 실행 및 상태 전이','권한과 데이터 무결성','테스트 누락과 실패 복구')[index]+'입니다.\n'
            context+='JSON 하나로 답하세요: {"approved":true 또는 false,"summary":"판단 근거","findings":[{"title":"문제","file":"파일:위치","severity":"critical/high/medium/low","evidence":"근거","reproduction":"재현 방법"}]}. 지적이 없으면 findings는 빈 배열입니다.\n'
            if group.get('peer_results'):context+='첫 독립 검수 이후 의견 확인입니다. 아래 쟁점만 근거로 재검토하세요:\n'+group['peer_results']
            try:
                engine.runner.start(state['task_id'],dict(id=member['run_id'],revision=state['revision'],role=group['stage'],mode='worktree',assignment=member['assignment'],parent=group['parent']),flow_id=state['id'],write_allowed=False,context=context)
            except c.Conflict as exc:
                if any(t in str(exc) for t in ('동시 실행 한도','정리 중','이미 실행 중')):
                    state.update(status='waiting_capacity',error=str(exc));engine._save(state);continue
                raise
        if not any(a['run_id']==member['run_id'] for a in state['attempts']):state['attempts'].append(dict(stage=group['stage'],run_id=member['run_id'],member=index,group_id=group['id']))
        run=runs.detail(engine.store,member['run_id']);member['status']=run['status'];member['error']=run.get('error')
        if run['status'] in runs.ACTIVE or run['id'] in engine.runner.children:continue
        if run['status']!='succeeded':
            stop(engine,state);state.update(status='paused',error='담당 '+str(index+1)+' 실행이 완료되지 않았습니다. 병렬 검수 미완료.');engine._save(state);return
        try:member['result']=parse(answers(engine.store,run['id'],final_only=True))
        except (ValueError,TypeError):
            stop(engine,state);state.update(status='paused',error='담당 '+str(index+1)+'의 판정 형식이 올바르지 않습니다. 성공으로 처리하지 않았습니다.');engine._save(state);return
    if not all('result' in m for m in group['members']):engine._save(state);return
    if capture(parent['workspace'])['digest']!=group['digest']:
        state.update(status='paused',restart_code=True,error='검수 대상이 변경되었습니다. 다시 검증하세요.');engine._save(state);return
    result=merge(group['members']);group['result']=result
    if result['disagreement'] and group['round']==0:
        prior=json.dumps([dict(assignment=m['assignment'],result=m['result']) for m in group['members']],ensure_ascii=False)
        state.setdefault('review_history',[]).append(json.loads(json.dumps(group)))
        group.update(round=1,peer_results=prior[:24000],members=[dict(assignment=m['assignment'],run_id=uuid.uuid4().hex,status='pending') for m in group['members']])
        state.update(status='running',error='의견이 달라 쟁점을 한 번 교차 검토합니다.');engine._save(state);return
    if result['disagreement']:
        state['feedback']=json.dumps(result,ensure_ascii=False)[-12000:]
        state.update(status='paused',restart_code=True,error='교차 검토 후에도 의견이 다릅니다. 지적 근거를 확인한 뒤 수정 단계로 재개하세요.');engine._save(state);return
    if not result['approved']:
        state.setdefault('review_history',[]).append(group);state['parallel_group']=None
        engine._retry(state,json.dumps(result,ensure_ascii=False));return
    state['parent']=group['members'][-1]['run_id']
    state['current_run']=None
    if group['stage']=='test':
        state['feedback']=result['summary'];state.setdefault('review_history',[]).append(group);state['parallel_group']=None
        state.update(stage='review',status='running',error=None)
    else:state.update(status='awaiting_approval',review=result,error=None)
    engine._save(state)

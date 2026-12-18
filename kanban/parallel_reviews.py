"""Durable, read-only review groups over one frozen workspace."""
import json
import uuid
import re
from . import collaboration as c, executions as runs
from .workspace_artifacts import capture, answers


VERDICTS=('pass','fail','unverified')
# Without a shared scale every finding came back as "medium", so rare inputs nobody had asked about used up the retries.
SEVERITY='''심각도 기준 (고치기 쉬운지가 아니라 실제 영향으로 정하세요):
- critical/high: 데이터 손실·보안 문제·핵심 기능이 동작하지 않음. 드문 입력에서만 일어나도 해당합니다.
- medium: 완료 조건이 정한 동작이 되지 않거나, 프로젝트에 실제로 있는 데이터 또는 보통의 사용에서 잘못된 결과가 남. 빈 값·없는 파일·특수문자처럼 흔한 경계 입력도 보통의 사용입니다.
- low: 나머지. 현재 데이터에 없고 일부러 만들어야 나오는 드문 입력 조합, 목표와 계획이 처리 방법을 정하지 않아 해석이 갈리는 동작, 표현·정리.
medium 이상이면 evidence에 어긋난 완료 조건과 함께 문제가 나는 실제 데이터나 보통의 사용 예를 쓰세요. 직접 만든 드문 입력밖에 없으면 low입니다.
'''
# What every test and review AI answers. "Could not check" is its own verdict: it never sends correct
# code back to implementation, and it never counts as a pass until the user checks the listed items.
FORMAT='''{"verdict":"pass 또는 fail 또는 unverified","summary":"판단 근거","findings":[{"title":"문제","file":"파일:위치","severity":"critical/high/medium/low","evidence":"근거","reproduction":"재현 방법"}],"unverified":[{"item":"확인하지 못한 완료 조건","reason":"확인하지 못한 이유","how":"사용자가 직접 확인하는 방법"}]}
판정 기준:
- pass: 완료 조건을 확인했고 심각도 medium 이상인 결함이 없음. low 지적은 pass로 답하면서 findings에 기록하세요. 프로그램이 사용자에게 보여 주고, 고칠지는 사용자가 정합니다.
- fail: 근거가 있는 medium 이상의 결함·회귀·누락을 찾음. findings에 기록하세요.
- unverified: 결함은 찾지 못했지만 이 실행 환경(읽기 전용, 직접 조작할 브라우저·네트워크·외부 서비스 없음)에서 확인할 수 없는 완료 조건이 남음. unverified에 항목별로 기록하세요.
확인 수단이 없다는 이유만으로 fail로 답하지 마세요. 확인하지 못한 완료 조건을 남긴 채 pass로 답하지도 마세요. 코드 읽기나 허용된 명령으로 확인할 수 있는 항목은 직접 확인한 뒤 판정하세요. 해당 항목이 없으면 findings와 unverified는 빈 배열입니다.
'''+SEVERITY


def verdict_of(result):
    """The verdict of a parsed result; results saved before the third verdict existed only have `approved`."""
    return result.get('verdict') or ('pass' if result['approved'] else 'fail')


def _unverified(value):
    if not isinstance(value,list) or len(value)>20:raise ValueError('확인하지 못한 항목 형식을 확인하세요.')
    items=[]
    for entry in value:
        if isinstance(entry,str):entry=dict(item=entry)
        if not isinstance(entry,dict) or not isinstance(entry.get('item'),str) or not entry['item'].strip() or any(not isinstance(entry.get(k,''),str) for k in ('reason','how')):
            raise ValueError('확인하지 못한 항목에는 내용과 이유가 필요합니다.')
        items.append({k:entry.get(k,'').strip()[:2000] for k in ('item','reason','how')})
    return items


def extract(raw):
    """The verdict object of a reply, also when the AI wrote sentences or a code fence around it."""
    text=raw.strip()
    try:return json.loads(text)
    except ValueError:pass
    decoder=json.JSONDecoder();found=[];position=text.find('{')
    while position!=-1:
        try:value,end=decoder.raw_decode(text,position)
        except ValueError:end=position+1
        else:
            if isinstance(value,dict) and ('verdict' in value or 'approved' in value):found.append(value)
        position=text.find('{',end)
    if not found:raise ValueError('판정 JSON이 없습니다.')
    if len({json.dumps([v.get('verdict'),v.get('approved')]) for v in found})>1:raise ValueError('서로 다른 판정이 함께 있습니다.')
    return found[-1]


def parse(raw):
    value=extract(raw)
    if not isinstance(value,dict) or not isinstance(value.get('summary'),str) or type(value.get('approved',False)) is not bool:
        raise ValueError('승인 여부와 판단 근거가 필요합니다.')
    if 'verdict' in value:verdict=value['verdict']
    elif 'approved' in value:verdict='pass' if value['approved'] else 'fail'
    else:verdict=None
    if verdict not in VERDICTS:raise ValueError('승인 여부와 판단 근거가 필요합니다.')
    if verdict=='pass' and value.get('approved') is False:verdict='fail'
    findings=value.get('findings',[])
    if not isinstance(findings,list) or len(findings)>30:raise ValueError('지적 목록 형식을 확인하세요.')
    for finding in findings:
        if not isinstance(finding,dict) or any(not isinstance(finding.get(k),str) for k in ('title','file','severity','evidence','reproduction')):
            raise ValueError('지적에는 제목·파일·심각도·근거·재현 방법이 필요합니다.')
        if finding['severity'] not in ('critical','high','medium','low'):raise ValueError('지적 심각도를 확인하세요.')
        if any(len(finding[k])>6000 for k in ('title','file','evidence','reproduction')):raise ValueError('지적 본문이 너무 깁니다.')
    unverified=_unverified(value.get('unverified',[]))
    if any(f['severity'] in ('critical','high') for f in findings):verdict='fail'
    elif verdict=='fail' and findings and all(f['severity']=='low' for f in findings):verdict='pass'  # the user decides about these, not another round of coding
    if verdict=='pass' and unverified:verdict='unverified'
    elif verdict=='unverified' and not unverified:
        unverified=[dict(item='검수 담당이 확인을 마치지 못했습니다.',reason=value['summary'][:2000],how='')]
    result=dict(approved=verdict=='pass',verdict=verdict,summary=value['summary'][:6000],findings=findings,unverified=unverified)
    checks=value.get('checks')
    if isinstance(checks,list) and 0<len(checks)<=20 and all(
            isinstance(item,dict) and item.get('status') in ('verified','implemented','pending')
            and isinstance(item.get('evidence'),str) and item['evidence'].strip() for item in checks):
        result['checks']=[dict(status=item['status'],evidence=item['evidence'][:500]) for item in checks]
    return result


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
    unverified={}
    for index,member in enumerate(members):
        for entry in member['result'].get('unverified',[]):
            unverified.setdefault(entry['item'],dict(entry,reviewers=[]))['reviewers'].append(index+1)
    verdicts=[verdict_of(m['result']) for m in members];failed=[v=='fail' for v in verdicts]
    # Only "a defect exists" against "no defect found" is a disagreement worth a cross review.
    verdict='fail' if any(failed) else 'unverified' if 'unverified' in verdicts else 'pass'
    result=dict(approved=verdict=='pass',verdict=verdict,disagreement=any(failed) and not all(failed),unverified=list(unverified.values())[:20],
                summary='\n'.join(str(i+1)+'. '+m['result']['summary'] for i,m in enumerate(members)),findings=list(findings.values()))
    checks=[m['result'].get('checks',[]) for m in members]
    if checks and checks[0] and all(len(group)==len(checks[0]) for group in checks):
        order=('pending','implemented','verified')
        result['checks']=[dict(status=min((i['status'] for i in group),key=order.index),
                               evidence=' / '.join(i['evidence'] for i in group)) for group in zip(*checks)]
    return result


def notes(state):
    """Findings that did not send the code back, for exactly the code that is verified now."""
    return [n for n in state.get('notes') or [] if n['digest']==state.get('verified_digest')]


def keep_notes(state,stage,findings,accepted=False):
    key=lambda f:(f['file'].split(':')[0].strip(),f['title'].strip())
    kept=notes(state);known={key(n) for n in kept}
    if accepted:kept=[n for n in kept if key(n) not in {key(f) for f in findings}];known={key(n) for n in kept}
    kept+=[dict({k:f[k] for k in ('title','file','severity','evidence','reproduction')},stage=stage,digest=state['verified_digest'],**({'accepted':True} if accepted else {})) for f in findings if key(f) not in known]
    state['notes']=kept[:60]


def notes_text(state):
    kept=notes(state)
    if not kept:return ''
    return ('이미 사용자에게 보여 주기로 기록한 지적 (같은 내용을 다시 보고하지 마세요. 심각도가 잘못됐다고 판단할 때만 근거와 함께 올바른 심각도로 보고하세요):\n'
            +''.join('- ['+n['severity']+(' · 사용자가 그대로 두기로 결정' if n.get('accepted') else '')+'] '+n['title']+' ('+n['file']+')\n' for n in kept[:20])
            +('사용자가 그대로 두기로 결정한 지적은 심각도와 관계없이 fail의 이유로 삼지 마세요. 그 밖의 새로운 결함은 평소처럼 판정하세요.\n' if any(n.get('accepted') for n in kept) else ''))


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


def disputed_files(group):
    """Only concrete findings from a reviewer who actually requested changes."""
    files=set()
    for member in group['members']:
        result=member['result']
        if verdict_of(result)!='fail':
            continue
        for item in result['findings']:
            if (item['severity'] in ('medium','high','critical') and
                    all(item[k].strip() for k in ('title','evidence','reproduction'))):
                files.add(re.sub(r':\d+(?:[-:]\d+)?$', '', item['file'].strip()))
    return files


def repair_disagreement(engine,state,group,parent):
    """One bounded retry. Never convert a disagreement to an approval."""
    from . import automation, workflows
    if (not automation.automatic(state) or state.get('dispute_retry') or
            state['retries']>=state['max_retries'] or group['digest']!=state.get('verified_digest')):
        return False
    previous=next((g for g in reversed(state.get('review_history',[]))
                   if g['id']==group['id'] and g['round']==0 and g['digest']==group['digest']),None)
    if not previous:
        return False
    files=disputed_files(group)
    if not files or not files.issubset(disputed_files(previous)):
        return False
    changed={name for status,name in workflows.changed_files(parent) if status in ('A','M')}
    if not files.issubset(changed):
        return False
    needed=2+bool(state.get('browser_check'))+sum(len(c.members(state['roles'][k])) for k in ('test','review'))
    with engine.store.connect() as db:
        used=db.execute('SELECT count(*) FROM workspace_runs WHERE flow_id=?',(state['id'],)).fetchone()[0]
    if used+needed>state['max_runs']:
        return False
    try:
        engine._require_time(state)
    except ValueError:
        return False
    state['dispute_retry']=dict(group=group['id'],digest=group['digest'],files=sorted(files))
    state['review_history'].append(group)
    state['parallel_group']=None
    automation.event(state,'교차 검토에서 재현 근거가 남은 변경 파일 자동 수정 · '+', '.join(sorted(files))[:300])
    engine._retry(state,json.dumps(group['result'],ensure_ascii=False))
    return True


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
            context+='JSON 하나로 답하세요: '+FORMAT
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
        if repair_disagreement(engine,state,group,parent):
            return
        state['feedback']=json.dumps(result,ensure_ascii=False)[-12000:];engine.hold_rejection(state,result)
        state.update(status='paused',restart_code=True,error='교차 검토 후에도 의견이 다릅니다. 지적 근거를 확인한 뒤 수정 단계로 재개하세요.');engine._save(state);return
    if result['verdict']=='fail':
        state.setdefault('review_history',[]).append(group);state['parallel_group']=None
        engine._retry(state,json.dumps(result,ensure_ascii=False));return
    keep_notes(state,group['stage'],result['findings'])
    state['parent']=group['members'][-1]['run_id']
    state['current_run']=None
    if result['verdict']=='unverified':
        if group['stage']=='test':
            state.setdefault('review_history',[]).append(group);state['parallel_group']=None
        engine.await_check(state,result);return
    if group['stage']=='test':
        state['feedback']=result['summary'];state.setdefault('review_history',[]).append(group);state['parallel_group']=None
        state.update(stage='review',status='running',error=None)
        from .automation import manual_gate
        manual_gate(state)
    else:state.update(status='awaiting_approval',review=result,error=None)
    engine._save(state)

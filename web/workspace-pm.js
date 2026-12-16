'use strict';
/* PM 보드 (프로젝트 화면의 탭). 저장하는 것은 에픽·우선순위·선행 작업뿐이고,
   진행 상태·다음 순서·위험·보고서는 서버가 작업 기록에서 계산한 값을 그대로 보여 준다. */
const WorkspacePM = (() => {
 let generation=0;
 const STATE={done:'완료',running:'진행 중',attention:'내 확인 필요',blocked:'선행 대기',ready:'시작 가능'};
 const TONE={done:'done',running:'running',attention:'attention',blocked:'',ready:''};
 const EPIC={empty:'작업 없음',done:'완료',attention:'내 확인 필요',in_progress:'진행 중',not_started:'시작 전',closed:'닫음'};
 const EPIC_TONE={done:'done',attention:'attention',in_progress:'running'};
 const newId=()=>[...crypto.getRandomValues(new Uint8Array(16))].map(b=>b.toString(16).padStart(2,'0')).join('');

 const RSTATUS={running:'조사 중',stopping:'중단 중',succeeded:'완료',failed:'실패',stopped:'중단됨',interrupted:'서버 종료로 중단'};
 const RTONE={running:'running',stopping:'running',succeeded:'done',failed:'attention',stopped:'',interrupted:'attention'};
 const HOST={claude:'Claude Code',codex:'Codex'};

 async function mount({api,esc,board,toast,defaults,catalog}) {
  const token=++generation,host=document.querySelector('#pm-panel');if(!host)return;
  const alive=()=>token===generation&&host.isConnected;
  let data=null,editing=null,epicForm=null,notice='';
  let research=null,adopting=null,resuming=null,asking={},draft={topic:'',kind:'',tool:'',model:null,effort:'',minutes:''},researchError='',pollTimer=null;
  const when=value=>new Date(value).toLocaleString('ko-KR');
  const priority=(value,cause)=>'<span class="tag pm-p'+value+'" title="'+esc(data.priorities[value])+(cause?' · 기다리는 작업의 우선순위를 이어받음':'')+'">P'+value+(cause?'↑':'')+'</span>';
  const bar=summary=>'<progress class="pm-progress" max="100" value="'+summary.progress+'" aria-label="진행률 '+summary.progress+'%"></progress>';
  const byId=id=>data.tasks.find(t=>t.id===id);

  function planForm(task){
   const others=data.tasks.filter(t=>t.id!==task.id&&!t.archived),chosen=new Set(task.depends_on.map(d=>d.id));
   const epics=data.epics.filter(e=>!e.closed||e.id===task.epic_id);
   return '<form class="pm-form" data-pm-plan="'+esc(task.id)+'" data-revision="'+task.plan_revision+'">'+
    '<div class="pm-form-row"><label>우선순위<select name="priority">'+Object.entries(data.priorities).map(([k,v])=>'<option value="'+k+'"'+(Number(k)===task.priority?' selected':'')+'>P'+k+' · '+esc(v)+'</option>').join('')+'</select></label>'+
    '<label>에픽<select name="epic"><option value="">에픽 없음</option>'+epics.map(e=>'<option value="'+esc(e.id)+'"'+(e.id===task.epic_id?' selected':'')+'>'+esc(e.title)+(e.closed?' (닫음)':'')+'</option>').join('')+'</select></label></div>'+
    '<fieldset class="pm-deps"><legend>선행 작업 — 먼저 원본에 반영되어야 하는 작업</legend>'+(others.length?others.map(t=>'<label class="check"><input type="checkbox" name="depends" value="'+esc(t.id)+'"'+(chosen.has(t.id)?' checked':'')+'><span>'+esc(t.title)+'</span><small>'+STATE[t.state]+'</small></label>').join(''):'<p class="hint">이 프로젝트에 다른 작업이 없습니다.</p>')+
    task.depends_on.filter(d=>d.archived).map(d=>'<label class="check"><input type="checkbox" name="depends" value="'+esc(d.id)+'" checked><span>'+esc(d.title)+'</span><small>보관됨</small></label>').join('')+'</fieldset>'+
    '<label>변경 사유 (선택 · 계획 변경 이력에 남습니다)<input name="reason" maxlength="500" autocomplete="off" placeholder="예: 출시 일정이 당겨짐"></label>'+
    '<p class="form-error" role="alert"></p><div class="actions"><button type="button" class="quiet" data-pm="cancel">취소</button><button type="submit" class="primary">계획 저장</button></div></form>';
  }
  function taskRow(task){
   const waiting=task.depends_on.filter(d=>task.blocked_by.includes(d.id)),met=task.depends_on.filter(d=>!task.blocked_by.includes(d.id));
   const detail=[waiting.length?'<span class="pm-waiting">선행 대기: '+waiting.map(d=>esc(d.title)+(d.archived?' (보관됨)':'')).join(', ')+'</span>':'',met.length?'선행 완료: '+met.map(d=>esc(d.title)).join(', '):'',task.dependents.length?'이 작업을 기다리는 작업 '+task.dependents.length+'개':'',task.out_of_order?'<span class="pm-waiting">선행 작업보다 먼저 시작함</span>':''].filter(Boolean).join(' · ');
   return '<div class="pm-task" data-task="'+esc(task.id)+'"><div class="pm-task-line">'+priority(task.effective_priority,task.effective_priority!==task.priority)+'<div class="pm-task-title"><a href="/#task/'+esc(task.id)+'">'+esc(task.title)+'</a>'+(detail?'<small>'+detail+'</small>':'')+'</div><span class="tag '+TONE[task.state]+'">'+STATE[task.state]+'</span>'+(task.archived?'<span class="tag">보관됨</span>':'<button type="button" class="quiet small" data-pm="plan" data-id="'+esc(task.id)+'" aria-expanded="'+(editing===task.id)+'">계획 수정</button>')+'</div>'+(editing===task.id?planForm(task):'')+'</div>';
  }
  function epicEditor(epic){
   return '<form class="pm-form" data-pm-epic="'+esc(epic?.id||'')+'" data-revision="'+(epic?.revision||0)+'"><label>에픽 이름<input name="title" required maxlength="120" autocomplete="off" value="'+esc(epic?.title||'')+'" placeholder="예: 결제 기능 출시"></label><label>목표 — 이 에픽이 끝났다고 볼 수 있는 상태<textarea name="objective" required maxlength="4000" rows="3">'+esc(epic?.objective||'')+'</textarea></label>'+(epic?'<label class="check"><input type="checkbox" name="closed"'+(epic.closed?' checked':'')+'> 에픽 닫기 (새 작업을 추가하지 않음)</label>':'')+'<p class="form-error" role="alert"></p><div class="actions"><button type="button" class="quiet" data-pm="cancel">취소</button><button type="submit" class="primary">'+(epic?'에픽 저장':'에픽 추가')+'</button></div></form>';
  }
  function epicCard(epic){
   const members=epic.task_ids.map(byId).filter(Boolean);
   return '<article class="pm-epic'+(epic.closed?' closed':'')+'" data-epic="'+esc(epic.id)+'"><div class="row between"><h3>'+esc(epic.title)+'</h3><div class="row"><span class="tag '+(EPIC_TONE[epic.status]||'')+'">'+EPIC[epic.status]+'</span><span class="pm-count">완료 '+epic.summary.done+'/'+epic.summary.all+'</span><button type="button" class="quiet small" data-pm="epic-edit" data-id="'+esc(epic.id)+'">수정</button></div></div><p class="pm-objective">'+esc(epic.objective)+'</p>'+bar(epic.summary)+(epicForm===epic.id?epicEditor(epic):'')+(members.length?members.map(taskRow).join(''):'<p class="hint">아직 작업이 없습니다. 아래 작업의 「계획 수정」에서 이 에픽을 선택하세요.</p>')+'</article>';
  }
  function historyLine(entry){
   const epicName=id=>data.epics.find(e=>e.id===id)?.title||'삭제된 에픽';
   if(entry.kind!=='task_planned')return '에픽 「'+esc(entry.title)+'」 '+({epic_created:'추가',epic_edited:'수정',epic_closed:'닫음',epic_reopened:'다시 열음'}[entry.kind]||'변경');
   const changes=[];
   if(entry.before.priority!==entry.after.priority)changes.push('우선순위 P'+entry.before.priority+' → P'+entry.after.priority);
   if(entry.before.epic_id!==entry.after.epic_id)changes.push('에픽 '+(entry.after.epic_id?'「'+esc(epicName(entry.after.epic_id))+'」':'없음'));
   if(JSON.stringify(entry.before.depends_on)!==JSON.stringify(entry.after.depends_on))changes.push('선행 작업 '+(entry.after.depends_on.length?entry.after.depends_on.map(id=>'「'+esc(entry.depends_titles?.[id]||'작업')+'」').join(', '):'없음'));
   return '「'+esc(entry.title)+'」 '+changes.join(' · ')+(entry.reason?'<br><span class="pm-reason">사유: '+esc(entry.reason)+'</span>':'');
  }

  /* ---------- 아이디어·리서치 ---------- */
  const tokens=n=>n>=1000000?(n/1000000).toFixed(1)+'M':n>=1000?Math.round(n/1000)+'K':String(n);
  const elapsed=s=>s>=60?Math.floor(s/60)+'분 '+(s%60)+'초':s+'초';
  /* 고른 도구에서 실제로 쓸 모델·노력. 고르지 않았으면 기본 팀의 계획 담당 설정, 그것도 목록에 없으면 도구 기본 모델. */
  function researchAssignment(tool){
   const models=catalog?.tools?.[tool]?.models||[],planned=defaults?.roles?.plan?.tool===tool?defaults.roles.plan:null;
   if(!models.length)return {tool,model:planned?.model||'',effort:planned?.effort||'medium'};
   const model=models.find(m=>m.value===draft.model)||models.find(m=>m.value===(planned?.model||''))||models[0];
   const wanted=[draft.effort,planned?.effort,'medium'].find(v=>model.efforts.includes(v));
   return {tool,model:model.value,effort:wanted||model.efforts[0]};
  }
  function researchForm(){
   if(!research)return '<p class="loading">리서치 기록을 불러오고 있습니다…</p>';
   if(research.unsupported)return '<p class="unsupported">서버 업데이트 필요 · 서버를 다시 시작하면 아이디어·리서치를 사용할 수 있습니다.</p>';
   const kinds=Object.entries(research.kinds),ready=kinds.filter(([,k])=>k.skill),kind=ready.some(([id])=>id===draft.kind)?draft.kind:ready[0]?.[0]||'';
   const planned=defaults?.roles?.plan?.tool,tool=research.hosts.includes(draft.tool)?draft.tool:research.hosts.includes(planned)?planned:research.hosts[0];
   const busy=research.research.some(r=>['running','stopping'].includes(r.status));
   const a=researchAssignment(tool),models=catalog?.tools?.[tool]?.models||[],labels=catalog?.effort_labels||{};
   const efforts=models.find(m=>m.value===a.model)?.efforts||[a.effort];
   const picker=models.length?'<div class="pm-form-row"><label>모델<select name="model">'+models.map(m=>'<option value="'+esc(m.value)+'"'+(m.value===a.model?' selected':'')+'>'+esc(m.label)+'</option>').join('')+'</select></label>'+
    '<label>추론 노력<select name="effort"'+(efforts.length===1&&efforts[0]==='default'?' disabled':'')+'>'+efforts.map(v=>'<option value="'+esc(v)+'"'+(v===a.effort?' selected':'')+'>'+esc(labels[v]||v)+'</option>').join('')+'</select></label></div>':'';
   const limits=research.limits.minutes||[],limit=Number(draft.minutes)||research.limits.default_minutes;
   const limitPicker=limits.length?'<label>실행 시간 제한<select name="minutes">'+limits.map(m=>'<option value="'+m+'"'+(m===limit?' selected':'')+'>'+(m>=60&&m%60===0?(m/60)+'시간':m+'분')+'</option>').join('')+'</select></label>':'';
   return '<form id="pm-research-form"><label>조사할 아이디어·주제<textarea name="topic" required maxlength="4000" rows="3" placeholder="예: 1인 개발자를 위한 AI 코드 리뷰 도구 — 한국 시장, 월 구독 모델">'+esc(draft.topic)+'</textarea></label>'+
    '<div class="pm-form-row"><label>조사 유형<select name="kind">'+kinds.map(([id,k])=>'<option value="'+id+'"'+(id===kind?' selected':'')+(k.skill?'':' disabled')+'>'+esc(k.label)+(k.skill?'':' (스킬 미설치)')+'</option>').join('')+'</select></label>'+
    '<label>담당 AI<select name="tool">'+research.hosts.map(h=>'<option value="'+h+'"'+(h===tool?' selected':'')+'>'+HOST[h]+'</option>').join('')+'</select></label></div>'+picker+limitPicker+
    '<p class="hint">이 실행에만 <b>웹 검색을 허용</b>합니다. 파일을 수정하지 않고 프로젝트가 아닌 빈 폴더에서 실행하며, 결과는 보고서로만 저장됩니다. 구독 사용량이 들고, 고른 시간 제한에 도달하면 보고서 없이 중단됩니다. 높은 추론 노력은 오래 걸리니 제한을 넉넉히 두세요. 보고서의 수치와 출처는 직접 확인하세요.</p>'+
    (ready.length?'':'<p class="unsupported">조사 방법 스킬이 설치되어 있지 않습니다. <code>python3 scripts/register_pm_skills.py</code>를 실행하세요.</p>')+(research.available?'':'<p class="unsupported">이 서버에는 리서치 실행기가 연결되어 있지 않습니다.</p>')+
    '<p class="form-error" role="alert">'+esc(researchError)+'</p><div class="actions">'+(busy?'<span class="muted">다른 조사가 끝난 뒤 시작할 수 있습니다.</span>':'')+'<button type="submit" class="primary"'+(busy||!ready.length||!research.available?' disabled':'')+'>조사 시작</button></div></form>';
  }
  function adoptForm(r){
   const p=r.proposal||{epic:{title:'',objective:''},tasks:[]};
   return '<form class="pm-form" data-pm-adopt="'+esc(r.id)+'"><p class="hint">'+(r.proposal?'AI가 제안한 초안입니다. 고친 내용 그대로 에픽과 작업이 만들어집니다.':'AI가 초안을 제안하지 않았습니다. 에픽만 직접 입력해 만들 수 있습니다.')+' 작업은 「준비됨」 상태로 생기며 자동으로 시작하지 않습니다.</p>'+
    '<label>에픽 이름<input name="title" required maxlength="120" autocomplete="off" value="'+esc(p.epic.title)+'"></label><label>에픽 목표<textarea name="objective" required maxlength="4000" rows="2">'+esc(p.epic.objective)+'</textarea></label>'+
    p.tasks.map((t,i)=>'<fieldset class="pm-draft-task" data-index="'+i+'"><legend><label class="check"><input type="checkbox" name="include" checked> 작업 '+(i+1)+(t.depends_on.length?' · 선행: '+t.depends_on.map(d=>'작업 '+(d+1)).join(', '):'')+'</label></legend><label>작업 이름<input name="task-title" maxlength="120" autocomplete="off" value="'+esc(t.title)+'"></label><label>목표·완료 조건<textarea name="task-goal" maxlength="10000" rows="2">'+esc(t.goal)+'</textarea></label><label>우선순위<select name="task-priority">'+Object.entries(data.priorities).map(([k,v])=>'<option value="'+k+'"'+(Number(k)===t.priority?' selected':'')+'>P'+k+' · '+esc(v)+'</option>').join('')+'</select></label></fieldset>').join('')+
    '<p class="form-error" role="alert"></p><div class="actions"><button type="button" class="quiet" data-pm="adopt-cancel">취소</button><button type="submit" class="primary">에픽·작업 만들기</button></div></form>';
  }
  function resumeForm(r){
   const tool=r.assignment.tool,models=catalog?.tools?.[tool]?.models||[],labels=catalog?.effort_labels||{};
   const model=models.find(m=>m.value===resuming.model)||models.find(m=>m.value===r.assignment.model)||models[0];
   const efforts=model?model.efforts:[r.assignment.effort],effort=[resuming.effort,r.assignment.effort,'medium'].find(v=>efforts.includes(v))||efforts[0];
   const limits=research.limits.minutes||[],limit=resuming.minutes||Math.max(r.limit_minutes||0,research.limits.default_minutes);
   return '<form class="pm-form" data-pm-resume="'+esc(r.id)+'"><p class="hint">같은 대화를 이어받아 이미 조사한 내용은 다시 검색하지 않고 보고서를 마칩니다. 모델·추론 노력·시간 제한은 바꿀 수 있습니다. 대화 기록이 '+(HOST[tool]||tool)+'에만 있어 AI 도구는 바꿀 수 없고, 조사 유형도 처음 지시한 그대로입니다.</p>'+
    '<div class="pm-form-row">'+(models.length?'<label>모델<select name="model">'+models.map(m=>'<option value="'+esc(m.value)+'"'+(m===model?' selected':'')+'>'+esc(m.label)+'</option>').join('')+'</select></label><label>추론 노력<select name="effort">'+efforts.map(v=>'<option value="'+esc(v)+'"'+(v===effort?' selected':'')+'>'+esc(labels[v]||v)+'</option>').join('')+'</select></label>':'')+
    '<label>실행 시간 제한<select name="minutes">'+limits.map(m=>'<option value="'+m+'"'+(m===limit?' selected':'')+'>'+(m>=60&&m%60===0?(m/60)+'시간':m+'분')+'</option>').join('')+'</select></label></div>'+
    '<p class="form-error" role="alert"></p><div class="actions"><button type="button" class="quiet" data-pm="resume-cancel">취소</button><button type="submit" class="primary">이어서 하기</button></div></form>';
  }
  const TURN={running:'답변 중',done:'',failed:'실패',stopped:'중단됨'};
  function askForm(r,busy){
   const d=asking[r.id]||{},tool=r.assignment.tool,models=catalog?.tools?.[tool]?.models||[],labels=catalog?.effort_labels||{};
   const model=models.find(m=>m.value===d.model)||models.find(m=>m.value===r.assignment.model)||models[0];
   const efforts=model?model.efforts:[r.assignment.effort],effort=[d.effort,r.assignment.effort,'medium'].find(v=>efforts.includes(v))||efforts[0];
   const limits=research.limits.minutes||[],limit=d.minutes||limits[0];
   return '<form class="pm-form pm-ask" data-pm-ask="'+esc(r.id)+'"><label>이어서 질문·요청<textarea name="question" required maxlength="4000" rows="2" placeholder="예: 2번 경쟁사의 가격 정책을 더 자세히 조사해줘">'+esc(d.question||'')+'</textarea></label>'+
    '<div class="pm-form-row">'+(models.length?'<label>모델<select name="model">'+models.map(m=>'<option value="'+esc(m.value)+'"'+(m===model?' selected':'')+'>'+esc(m.label)+'</option>').join('')+'</select></label><label>추론 노력<select name="effort">'+efforts.map(v=>'<option value="'+esc(v)+'"'+(v===effort?' selected':'')+'>'+esc(labels[v]||v)+'</option>').join('')+'</select></label>':'')+
    '<label>답변 시간 제한<select name="minutes">'+limits.map(m=>'<option value="'+m+'"'+(m===limit?' selected':'')+'>'+(m>=60&&m%60===0?(m/60)+'시간':m+'분')+'</option>').join('')+'</select></label></div>'+
    '<p class="form-error" role="alert"></p><div class="actions"><span class="muted">'+(busy?'다른 답변이 끝난 뒤 보낼 수 있습니다.':'같은 조사 대화를 이어받아 답합니다. 필요하면 웹을 더 검색하고 구독 사용량이 듭니다.')+'</span><button type="submit" class="primary"'+(busy||!research.available?' disabled':'')+'>질문 보내기</button></div></form>';
  }
  function threadView(r){
   const turns=r.thread||[],answered=turns.filter(t=>t.status==='done').length,busy=research.research.some(x=>(x.thread||[]).some(t=>t.status==='running'));
   return '<section class="pm-thread"><h4>후속 대화'+(turns.length?' · '+turns.length+'개':'')+'</h4>'+turns.map((t,i)=>{
    const meta=[when(t.created_at),'웹 조회 '+t.searches+'회',elapsed(t.seconds),t.usage?'토큰 '+tokens(t.usage.total_tokens):''].filter(Boolean).join(' · ');
    return '<div class="pm-turn" data-turn="'+esc(t.id)+'"><p class="pm-question"><b>질문 '+(i+1)+'</b>'+(TURN[t.status]?' <span class="tag '+(t.status==='running'?'attention':'')+'">'+TURN[t.status]+'</span>':'')+'<br>'+esc(t.question)+'</p><p class="hint">'+esc(meta)+'</p>'+
     (t.status==='running'?'<div class="actions"><span class="muted" role="status">답변을 작성하고 있습니다. 이 화면을 떠나도 계속됩니다.</span><button type="button" class="quiet small" data-pm="research-stop" data-id="'+esc(r.id)+'">중단</button></div>':'')+
     (t.error?'<p class="form-error">'+esc(t.error)+'</p>':'')+
     (t.answer?'<div class="pm-report-frame"><button type="button" class="quiet small pm-report-save" data-pm="answer-copy" data-id="'+esc(r.id)+'" data-turn="'+esc(t.id)+'">복사</button><pre class="pm-report" tabindex="0">'+esc(t.answer)+'</pre></div>':'')+'</div>';
   }).join('')+(answered?'<div class="actions pm-html-actions"><span class="muted" role="status">'+(r.digest_status==='running'?'AI가 보고서와 후속 대화를 다시 구성하고 있습니다…':r.digest_status==='done'?((r.digest_turns||0)>=answered?'후속 대화 '+answered+'개가 AI 구성에 반영됨':'새 답변은 아직 AI 구성에 반영되지 않았습니다'):'')+'</span><a class="button quiet small" href="/api/execution/research-html?id='+encodeURIComponent(r.id)+'&part=thread" target="_blank" rel="noopener" title="후속 대화만 질문별 섹션으로 엽니다. 보고서의 「HTML로 보기」 끝에도 같은 내용이 들어 있습니다.">대화 HTML로 보기</a><button type="button" class="quiet small" data-pm="research-compose" data-id="'+esc(r.id)+'"'+(r.digest_status==='running'?' disabled':'')+' title="웹 조사 없이 보고서와 후속 대화 내용으로 요약·카드·우선순위를 다시 만듭니다. 구독 사용량이 듭니다.">대화 포함해 AI로 구성</button></div>'+(r.thread_html_file?'<p class="hint pm-report-file">대화 HTML 파일: <code>'+esc(r.thread_html_file)+'</code></p>':''):'')+askForm(r,busy)+'</section>';
  }
  function researchCard(r){
   const active=['running','stopping'].includes(r.status),used=catalog?.tools?.[r.assignment.tool]?.models?.find(m=>m.value===r.assignment.model);
   const meta=[HOST[r.assignment.tool]||r.assignment.tool,used?used.label:r.assignment.model||'기본 모델',catalog?.effort_labels?.[r.assignment.effort]?'노력 '+catalog.effort_labels[r.assignment.effort]:'','웹 조회 '+r.searches+'회',elapsed(r.seconds),r.usage?'토큰 '+tokens(r.usage.total_tokens)+' (공급자 보고)':active?'':'사용량 미확인'].filter(Boolean).join(' · ');
   const epic=r.epic_id?data.epics.find(e=>e.id===r.epic_id):null;
   return '<article class="pm-research" data-research="'+esc(r.id)+'"><div class="row between"><div class="row"><span class="tag">'+esc(r.kind_label)+'</span><span class="tag '+RTONE[r.status]+'">'+RSTATUS[r.status]+'</span></div><time>'+when(r.created_at)+'</time></div><p class="pm-topic">'+esc(r.topic)+'</p><p class="hint">'+esc(meta)+'</p>'+
    (r.error?'<p class="form-error">'+esc(r.error)+'</p>':'')+
    (r.resumable?(resuming?.id===r.id?resumeForm(r):'<div class="actions"><span class="muted">조사한 내용을 이어받아 보고서를 마칠 수 있습니다.</span><button type="button" data-pm="research-resume" data-id="'+esc(r.id)+'">이어서 하기…</button></div>'):'')+
    (active?'<div class="actions"><span class="muted" role="status">웹을 조사하고 있습니다. 이 화면을 떠나도 계속됩니다.</span><button type="button" class="quiet small" data-pm="research-stop" data-id="'+esc(r.id)+'">중단</button></div>':'')+
    (r.report?'<details class="pm-report-box"><summary>보고서 보기 · 출처 '+r.sources.length+'개</summary><div class="pm-report-frame"><button type="button" class="quiet small pm-report-copy" data-pm="research-copy" data-id="'+esc(r.id)+'">복사</button><button type="button" class="quiet small pm-report-save" data-pm="research-save" data-id="'+esc(r.id)+'">MD 저장</button><pre class="pm-report" tabindex="0">'+esc(r.report)+'</pre></div>'+(r.file?'<p class="hint pm-report-file">MD 파일: <code>'+esc(r.file)+'</code>'+(r.html_file?'<br>HTML 파일: <code>'+esc(r.html_file)+'</code>':'')+'</p>':'')+(r.sources.length?'<p class="hint">출처 링크 (새 창 · 내용은 직접 확인하세요)</p><ul class="pm-sources">'+r.sources.map(u=>'<li><a href="'+esc(u)+'" target="_blank" rel="noopener noreferrer">'+esc(u)+'</a></li>').join('')+'</ul>':'<p class="hint">보고서에 출처 링크가 없습니다. 내용을 그대로 믿지 마세요.</p>')+'</details>':'')+
    (r.status==='succeeded'?'<div class="actions pm-html-actions"><span class="muted" role="status">'+(r.digest_status==='running'?'AI가 보고서를 카드·우선순위로 다시 구성하고 있습니다…':r.digest_status==='failed'?esc(r.digest_error||'AI 구성에 실패했습니다.'):r.digest_status==='done'?'AI 구성 적용됨 · 항목 '+r.digest.items.length+'개':'')+'</span><a class="button quiet small" href="/api/execution/research-html?id='+encodeURIComponent(r.id)+'" target="_blank" rel="noopener">HTML로 보기</a><button type="button" class="quiet small" data-pm="research-compose" data-id="'+esc(r.id)+'"'+(r.digest_status==='running'?' disabled':'')+' title="웹 조사 없이 보고서 내용만으로 요약·카드·우선순위를 만듭니다. 구독 사용량이 듭니다.">'+(r.digest_status==='done'?'AI 구성 다시 하기':'AI로 보기 좋게 구성')+'</button></div>':'')+
    (r.status==='succeeded'&&r.report?threadView(r):'')+
    (r.status==='succeeded'?(r.epic_id?'<p class="hint">채택됨 → 에픽 「'+esc(epic?.title||'')+'」 · 작업 '+r.task_ids.length+'개</p>':adopting===r.id?adoptForm(r):'<div class="actions"><button type="button" data-pm="adopt" data-id="'+esc(r.id)+'">에픽·작업 초안으로 채택'+(r.proposal?' (작업 '+r.proposal.tasks.length+'개 제안)':'')+'</button></div>'):'')+'</article>';
  }
  function researchList(){return research&&!research.unsupported?(research.research.length?research.research.map(researchCard).join(''):'<p class="hint">아직 조사한 기록이 없습니다.</p>'):'';}
  function paintResearch(){const form=host.querySelector('#pm-research-start'),list=host.querySelector('#pm-research-list');if(form)form.innerHTML=researchForm();if(list)list.innerHTML=researchList();}
  async function loadResearch(){
   clearTimeout(pollTimer);
   try{research=await api('execution/research?board='+encodeURIComponent(board.id));}
   catch(e){if(!alive())return;research={unsupported:true,research:[],kinds:{},hosts:[]};if(e.status!==404)researchError=e.message;}
   if(!alive())return;
   const open=host.querySelector('.pm-report-box[open]')?.closest('[data-research]')?.dataset.research;
   if(document.activeElement?.closest?.('[data-pm-ask]')){}
   else if(!adopting&&!resuming&&document.activeElement?.closest?.('#pm-research-form')==null)paintResearch();else if(!adopting&&!resuming){const list=host.querySelector('#pm-research-list');if(list)list.innerHTML=researchList();}
   if(open){const box=host.querySelector('[data-research="'+open+'"] .pm-report-box');if(box)box.open=true;}
   if(research.research?.some(r=>['running','stopping'].includes(r.status)||r.digest_status==='running'||(r.thread||[]).some(t=>t.status==='running')))pollTimer=setTimeout(()=>{if(alive())loadResearch();},3000);
  }
  function render(){
   const s=data.summary,loose=data.tasks.filter(t=>!t.epic_id);
   const queue=data.queue.length?'<ol class="pm-queue">'+data.queue.map(e=>'<li>'+priority(e.priority,e.inherited)+'<div><a href="/#task/'+esc(e.task_id)+'">'+esc(e.title)+'</a><small>'+esc(e.reason)+'</small></div><span class="tag '+(e.kind==='decision'?'attention':'')+'">'+(e.kind==='decision'?'내 확인':'시작 가능')+'</span></li>').join('')+'</ol>':'<p class="hint">지금 확인하거나 시작할 작업이 없습니다.</p>';
   const risks=data.risks.length?'<ul class="activity">'+data.risks.map(r=>'<li><a href="/#task/'+esc(r.task_id)+'">'+esc(r.title)+'</a><time>'+esc(r.detail)+'</time></li>').join('')+'</ul>':'<p class="hint">기록된 위험이 없습니다.</p>';
   const history=data.history.length?'<ul class="activity">'+data.history.map(h=>'<li>'+historyLine(h)+'<time>'+when(h.at)+'</time></li>').join('')+'</ul>':'<p class="hint">아직 계획을 바꾼 기록이 없습니다.</p>';
   host.innerHTML='<p role="status" class="tool-message pm-notice">'+esc(notice)+'</p>'+
    '<div class="pm-overview"><b>진행률 '+s.progress+'%</b><span>완료 '+s.done+' / 전체 '+s.all+'</span><span>시작 가능 '+s.ready+'</span><span>선행 대기 '+s.blocked+'</span><span>위험 '+data.risks.length+'</span>'+bar(s)+'</div>'+
    '<div class="two-col"><div><section class="card"><h2>아이디어·리서치</h2><p class="hint">작업을 만들기 전에 아이디어와 시장을 조사합니다. 완료된 보고서는 에픽과 작업 초안으로 채택할 수 있습니다.</p><div id="pm-research-start">'+researchForm()+'</div><div id="pm-research-list">'+researchList()+'</div></section><section class="card section-gap"><h2>다음 순서</h2><p class="hint">내 확인이 필요한 작업이 먼저, 그다음 선행 작업이 끝난 작업을 우선순위 순으로 보여 줍니다. 급한 작업이 기다리는 선행 작업은 그 우선순위를 이어받습니다(↑).</p>'+queue+'</section>'+
    '<section class="card section-gap"><div class="toolbar"><h2>에픽과 작업 계획</h2><button type="button" data-pm="epic-new">＋ 에픽 추가</button></div><p class="hint">에픽은 여러 작업을 묶는 목표입니다. 작업 상태는 실제 실행 기록에서 계산하며 여기서 바꾸지 않습니다. 선행 작업이 끝나지 않아도 시작을 막지는 않고 위험으로 표시합니다.</p>'+(epicForm==='new'?epicEditor(null):'')+
    data.epics.map(epicCard).join('')+'<article class="pm-epic"><div class="row between"><h3>에픽 없는 작업</h3><span class="pm-count">'+loose.length+'개</span></div>'+(loose.length?loose.map(taskRow).join(''):'<p class="hint">'+(data.tasks.length?'모든 작업이 에픽에 속해 있습니다.':'이 프로젝트에 작업이 없습니다. 「＋ 새 작업」으로 시작하세요.')+'</p>')+'</article></section></div>'+
    '<aside class="right-rail"><section class="card"><h2>위험·막힘 <span class="count">'+data.risks.length+'</span></h2>'+risks+'</section>'+
    '<section class="card"><h2>진행 보고</h2><p class="hint">저장된 상태로 만든 보고문입니다. AI가 작성하지 않습니다.</p><pre class="pm-report" tabindex="0">'+esc(data.report)+'</pre><div class="actions"><button type="button" class="quiet small" data-pm="copy">보고문 복사</button></div></section>'+
    '<section class="card"><h2>계획 변경 이력</h2>'+history+'</section></aside></div>';
  }
  async function refresh(){
   try{data=await api('collaboration/pm?board='+encodeURIComponent(board.id));}
   catch(e){if(!alive())return;host.innerHTML=e.status===404?'<p class="unsupported">서버 업데이트 필요 · 실행 중인 서버가 이전 버전이라 PM 보드를 불러올 수 없습니다. 서버를 다시 시작하면 표시됩니다.</p>':'<p class="form-error" role="alert">'+esc(e.message)+'</p>';return;}
   if(alive())render();
  }
  async function submit(form,path,body){
   const failure=form.querySelector('.form-error'),button=form.querySelector('[type=submit]');failure.textContent='';button.disabled=true;
   try{await api(path,'POST',body);editing=epicForm=null;notice='저장했습니다.';await refresh();}
   catch(e){if(!alive())return;if(e.status===409){editing=epicForm=null;notice=e.message;await refresh();}else{failure.textContent=e.message;button.disabled=false;}}
  }
  async function startResearch(form){
   const button=form.querySelector('[type=submit]');button.disabled=true;researchError='';
   const assignment=researchAssignment(form.elements.tool.value);
   if(!form.dataset.requestId)form.dataset.requestId=newId();
   try{await api('execution/research-start','POST',{id:form.dataset.requestId,board_id:board.id,topic:form.elements.topic.value.trim(),kind:form.elements.kind.value,assignment,...(form.elements.minutes?{minutes:Number(form.elements.minutes.value)}:{})});draft.topic='';}
   catch(e){if(!alive())return;researchError=e.message;}
   if(document.activeElement?.closest?.('#pm-research-form'))document.activeElement.blur();
   await loadResearch();
  }
  async function resume(form){
   const failure=form.querySelector('.form-error'),button=form.querySelector('[type=submit]'),r=research.research.find(x=>x.id===form.dataset.pmResume);failure.textContent='';button.disabled=true;
   const body={id:r.id,minutes:Number(form.elements.minutes.value)};
   if(form.elements.model)body.assignment={tool:r.assignment.tool,model:form.elements.model.value,effort:form.elements.effort.value};
   try{await api('execution/research-resume','POST',body);resuming=null;await loadResearch();paintResearch();}
   catch(e){if(!alive())return;failure.textContent=e.message;button.disabled=false;}
  }
  async function ask(form){
   const failure=form.querySelector('.form-error'),button=form.querySelector('[type=submit]'),r=research.research.find(x=>x.id===form.dataset.pmAsk);failure.textContent='';button.disabled=true;
   if(!form.dataset.requestId)form.dataset.requestId=newId();
   const body={id:r.id,ask_id:form.dataset.requestId,question:form.elements.question.value.trim(),minutes:Number(form.elements.minutes.value)};
   if(form.elements.model)body.assignment={tool:r.assignment.tool,model:form.elements.model.value,effort:form.elements.effort.value};
   try{await api('execution/research-ask','POST',body);if(!alive())return;asking[r.id]={...asking[r.id],question:''};document.activeElement?.blur?.();await loadResearch();}
   catch(e){if(!alive())return;failure.textContent=e.message;button.disabled=false;}
  }
  async function adopt(form){
   const failure=form.querySelector('.form-error'),button=form.querySelector('[type=submit]');failure.textContent='';
   const rows=[...form.querySelectorAll('.pm-draft-task')],kept=rows.filter(r=>r.querySelector('[name=include]').checked),position=new Map(kept.map((r,i)=>[Number(r.dataset.index),i]));
   const source=research.research.find(r=>r.id===form.dataset.pmAdopt)?.proposal?.tasks||[];
   const tasks=kept.map(r=>({title:r.querySelector('[name=task-title]').value.trim(),goal:r.querySelector('[name=task-goal]').value.trim(),priority:Number(r.querySelector('[name=task-priority]').value),depends_on:(source[Number(r.dataset.index)]?.depends_on||[]).filter(d=>position.has(d)).map(d=>position.get(d))}));
   button.disabled=true;
   try{await api('execution/research-adopt','POST',{id:form.dataset.pmAdopt,epic:{title:form.elements.title.value.trim(),objective:form.elements.objective.value.trim()},tasks});adopting=null;notice='리서치를 채택해 에픽과 작업 초안을 만들었습니다.';await refresh();await loadResearch();}
   catch(e){if(!alive())return;failure.textContent=e.message;button.disabled=false;}
  }
  host.addEventListener('input',e=>{if(e.target.closest('#pm-research-form')&&e.target.name==='topic')draft.topic=e.target.value;
   const box=e.target.closest('[data-pm-ask]');if(box&&e.target.name==='question')asking[box.dataset.pmAsk]={...asking[box.dataset.pmAsk],question:e.target.value};});
  host.addEventListener('change',e=>{
   const askBox=e.target.closest('[data-pm-ask]');
   if(askBox){const id=askBox.dataset.pmAsk,name=e.target.name;if(name==='question')return;asking[id]={...asking[id],[name]:name==='minutes'?Number(e.target.value):e.target.value};
    if(name==='model'){const card=askBox.closest('[data-research]'),r=research.research.find(x=>x.id===id);askBox.outerHTML=askForm(r,false);card.querySelector('[data-pm-ask] [name=model]')?.focus();}return;}
   const resumeBox=e.target.closest('[data-pm-resume]');
   if(resumeBox&&resuming){resuming[e.target.name]=e.target.name==='minutes'?Number(e.target.value):e.target.value;if(e.target.name==='model'){const card=resumeBox.closest('[data-research]'),r=research.research.find(x=>x.id===resuming.id);resumeBox.outerHTML=resumeForm(r);card.querySelector('[data-pm-resume] [name=model]')?.focus();}return;}
   const name=e.target.name;if(!e.target.closest('#pm-research-form')||!['kind','tool','model','effort','minutes'].includes(name))return;
   draft[name]=e.target.value;
   if(name==='tool'){draft.model=null;draft.effort='';}
   if(name==='tool'||name==='model'){const slot=host.querySelector('#pm-research-start');slot.innerHTML=researchForm();slot.querySelector('[name="'+name+'"]')?.focus();}
  });
  host.addEventListener('click',async e=>{
   const button=e.target.closest('[data-pm]');if(!button||!data)return;const action=button.dataset.pm;notice='';
   if(action==='plan'){editing=editing===button.dataset.id?null:button.dataset.id;epicForm=null;render();host.querySelector('[data-pm-plan] select')?.focus();}
   else if(action==='epic-new'){epicForm=epicForm==='new'?null:'new';editing=null;render();host.querySelector('[data-pm-epic] input')?.focus();}
   else if(action==='epic-edit'){epicForm=epicForm===button.dataset.id?null:button.dataset.id;editing=null;render();host.querySelector('[data-pm-epic] input')?.focus();}
   else if(action==='cancel'){editing=epicForm=null;render();}
   else if(action==='adopt'){adopting=button.dataset.id;paintResearch();host.querySelector('[data-pm-adopt] input')?.focus();}
   else if(action==='adopt-cancel'){adopting=null;paintResearch();}
   else if(action==='research-stop'){button.disabled=true;try{await api('execution/research-stop','POST',{id:button.dataset.id});}catch(e){researchError=e.message;}await loadResearch();}
   else if(action==='research-resume'){resuming={id:button.dataset.id};paintResearch();host.querySelector('[data-pm-resume] select')?.focus();}
   else if(action==='resume-cancel'){resuming=null;paintResearch();}
   else if(action==='research-compose'){button.disabled=true;researchError='';try{await api('execution/research-compose','POST',{id:button.dataset.id});}catch(e){researchError=e.message;}await loadResearch();if(researchError)paintResearch();}
   else if(action==='answer-copy'){const t=research.research.find(x=>x.id===button.dataset.id)?.thread?.find(x=>x.id===button.dataset.turn);try{await navigator.clipboard.writeText(t.answer);toast('답변을 복사했습니다.');}catch{toast('복사하지 못했습니다. 답변을 직접 선택해 복사하세요.');}}
   else if(action==='research-copy'){const r=research.research.find(x=>x.id===button.dataset.id);try{await navigator.clipboard.writeText(r.report);toast('보고서를 복사했습니다.');}catch{toast('복사하지 못했습니다. 보고서를 직접 선택해 복사하세요.');}}
   else if(action==='research-save'){
    const r=research.research.find(x=>x.id===button.dataset.id),link=document.createElement('a'),stamp=new Date(r.created_at),two=n=>String(n).padStart(2,'0');
    const text='# '+r.kind_label+' 리서치 보고서\n\n- **프로젝트**: '+board.name+'\n- **조사 시각**: '+when(r.created_at)+'\n\n## 조사 주제\n\n'+r.topic.split('\n').map(l=>'> '+l).join('\n')+'\n\n---\n\n'+r.report.trim()+'\n'+((r.thread||[]).some(t=>t.status==='done')?'\n## 후속 대화\n\n'+r.thread.filter(t=>t.status==='done').map((t,i)=>'### 질문 '+(i+1)+'\n\n'+t.question.split('\n').map(l=>'> '+l).join('\n')+'\n\n'+t.answer.trim()+'\n').join('\n'):'');
    link.href=URL.createObjectURL(new Blob([text],{type:'text/markdown;charset=utf-8'}));
    link.download=stamp.getFullYear()+'-'+two(stamp.getMonth()+1)+'-'+two(stamp.getDate())+'_'+two(stamp.getHours())+two(stamp.getMinutes())+'_'+r.kind_label.replace(/\s+/g,'-')+'.md';
    link.click();setTimeout(()=>URL.revokeObjectURL(link.href),1000);toast('다운로드 폴더에 MD 파일로 저장했습니다.');
   }
   else if(action==='copy'){try{await navigator.clipboard.writeText(data.report);toast('보고문을 복사했습니다.');}catch{toast('복사하지 못했습니다. 보고문을 직접 선택해 복사하세요.');}}
  });
  host.addEventListener('submit',e=>{
   const form=e.target;if(form.id==='pm-research-form'){e.preventDefault();return startResearch(form);}
   if(form.matches('[data-pm-adopt]')){e.preventDefault();return adopt(form);}
   if(form.matches('[data-pm-resume]')){e.preventDefault();return resume(form);}
   if(form.matches('[data-pm-ask]')){e.preventDefault();return ask(form);}
   if(!form.matches('[data-pm-plan],[data-pm-epic]'))return;e.preventDefault();
   if(form.matches('[data-pm-plan]'))return submit(form,'collaboration/pm/tasks/'+form.dataset.pmPlan,{revision:Number(form.dataset.revision),epic_id:form.elements.epic.value||null,priority:Number(form.elements.priority.value),depends_on:[...form.querySelectorAll('[name=depends]:checked')].map(i=>i.value),reason:form.elements.reason.value.trim()});
   const title=form.elements.title.value.trim(),objective=form.elements.objective.value.trim();
   if(form.dataset.pmEpic)return submit(form,'collaboration/pm/epics/'+form.dataset.pmEpic,{revision:Number(form.dataset.revision),title,objective,closed:form.elements.closed.checked});
   if(!form.dataset.requestId)form.dataset.requestId=newId();
   return submit(form,'collaboration/pm/epics',{id:form.dataset.requestId,board_id:board.id,title,objective});
  });
  await refresh();
  await loadResearch();
 }
 return {mount};
})();

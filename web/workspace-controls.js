/* Local execution controls. The server is authoritative for budgets, approval and undo. */
'use strict';
const WorkspaceControls = (() => {
 const modes={manual:'수동',assisted:'반자동',auto:'자율',night:'야간'};
 const descriptions={
  manual:'다음 단계로 넘어갈 때마다 확인합니다.',
  assisted:'계획과 원본 반영을 직접 승인합니다.',
  auto:'AI가 작성한 계획을 자동 승인합니다. 확인 질문과 원본 반영은 직접 처리합니다.',
  night:'계획을 자동 승인하고 설정한 실행 한도 안에서 진행합니다. 작업 결과를 요약하여 보관하며 원본 반영은 직접 합니다.'
 };
 const roles={plan:'설계',code:'구현',test:'테스트',review:'검수'};
 // Pure view of the isolated Google Chrome run output. Display only: it never changes approval state.
 // No inline style (blocked by style-src 'self'); .feedback-text keeps line breaks and wraps long runs.
 function chromeSuiteView(state,esc){
  const result=state?.validation_result,text=result?.chrome_suite;
  if(typeof text!=='string'||!text.trim())return '';
  const current=Boolean(result.digest)&&Boolean(state.verified_digest)&&result.digest===state.verified_digest;
  const label='Google Chrome 격리 시험'+(current?'':' · 이전 코드의 기록 (현재 검증 아님)');
  return '<details class="chrome-suite'+(current?'':' stale')+'"><summary>'+esc(label)+'</summary>'+
   (current?'':'<p class="hint">'+esc('이후 코드가 바뀌어 이 기록은 현재 코드의 검증 결과가 아닙니다.')+'</p>')+
   '<pre class="feedback-text">'+esc(text)+'</pre></details>';
 }
 function mount({q,task,esc,api,act,getState,changed}){
  const setup=q('#flow-setup');
  setup.insertAdjacentHTML('beforeend',`
   <details class="run-options"><summary>진행 방식 · 예약 · 완료 조건</summary>
    <div class="execution-controls">
     <label>진행 방식<select id="run-mode">${Object.entries(modes).map(([k,v])=>'<option value="'+k+'">'+v+'</option>').join('')}</select></label>
     <label>예약 시작 (선택)<input type="datetime-local" id="run-time"></label>
     <label>실행 횟수 한도<input id="run-max" type="number" min="6" max="20"></label>
     <label>사용 한도 도달 시 대체 담당<select id="run-fallback"><option value="">직접 선택</option>${Object.entries(roles).filter(([k])=>task.roles[k]).map(([k,name])=>'<option value="'+k+'">'+name+' · '+esc(task.roles[k].tool)+' '+esc(task.roles[k].model||'기본')+'</option>').join('')}</select></label>
    </div>
    <p id="run-mode-note" class="hint"></p><p class="hint">예약 시각에 서버가 꺼져 있으면 다시 켠 후 시작합니다. 대체 담당은 단일 담당 단계에만 적용합니다.</p>
    <label>완료 조건 (한 줄에 하나, 최대 20개)<textarea id="run-criteria" rows="3" placeholder="예) 저장 후 다시 열어도 값이 유지된다"></textarea></label>
    <label class="check"><input type="checkbox" id="run-compare">브라우저 확인 시 기준 커밋의 화면도 촬영해 비교</label>
    <label class="check"><input type="checkbox" id="run-use-memory">저장한 프로젝트 기억을 이번 작업의 AI에 전달</label>
   </details>`);
  setup.insertAdjacentHTML('afterend',`<details class="run-options" id="run-memory"><summary>프로젝트 기억</summary>
   <p class="hint">규칙, 과거 오류와 결정 사항을 저장합니다. 사용을 선택한 새 작업에만 전달합니다. 비밀값은 적지 마세요.</p>
   <textarea aria-label="프로젝트 기억" rows="3" maxlength="4000" disabled></textarea>
   <div class="row"><button type="button" data-save>저장</button><button type="button" data-append hidden>최근 검수 메모 가져오기</button><button type="button" data-clear>삭제</button><span role="status"></span></div>
   </details><section id="run-report" class="run-options" hidden></section>`);
  const mode=q('#run-mode'),limit=q('#run-max'),note=q('#run-mode-note');
  mode.value='assisted';
  limit.value=Object.values(task.roles).some(a=>a.additional?.length)?20:12;
  mode.onchange=()=>{note.textContent=descriptions[mode.value];};
  mode.onchange();
  setup.addEventListener('input',changed);
  const memory=q('#run-memory'),input=memory.querySelector('textarea'),message=memory.querySelector('[role=status]');
  async function update(data){
   const buttons=memory.querySelectorAll('button');
   buttons.forEach(b=>b.disabled=true);
   input.disabled=true;
   try{
    const result=await api('execution/project-memory/'+task.id,'POST',data);
    input.value=result.text;
    memory.dataset.loaded='yes';
    message.textContent='text' in data?(result.text?'저장했습니다.':'삭제했습니다.'):'';
    changed();
   }catch(e){message.textContent=e.message;}
   finally{buttons.forEach(b=>b.disabled=false);input.disabled=!memory.dataset.loaded;}
  }
  memory.ontoggle=()=>{if(memory.open&&!memory.dataset.loaded)update({});};
  memory.querySelector('[data-save]').onclick=()=>{if(memory.dataset.loaded)update({text:input.value});};
  const append=memory.querySelector('[data-append]');
  append.onclick=()=>{
   const state=getState();
   if(!state?.review?.summary||!memory.dataset.loaded)return;
   const text=[input.value,task.title+' · '+state.review.summary].filter(Boolean).join('\n');
   if(text.length>4000){message.textContent='4,000자를 넘습니다. 기존 메모를 줄여 주세요.';return;}
   input.value=text;
   message.textContent='내용을 검토한 뒤 저장하세요.';
  };
  memory.querySelector('[data-clear]').onclick=()=>{if(memory.dataset.loaded&&confirm('프로젝트 기억을 삭제할까요? 기존 작업 기록은 유지됩니다.'))update({text:''});};
  function options(browser){
   const when=q('#run-time').value;
   if(when&&!(Date.parse(when)>Date.now()))throw Error('미래 시각을 선택하세요.');
   if(!limit.value||!limit.checkValidity())throw Error('실행 횟수는 6~20회로 지정하세요.');
   if(q('#run-compare').checked){
    if(!browser)throw Error('화면 비교를 사용하려면 브라우저 확인을 켜세요.');
    browser.compare=true;
   }
   return {max_runs:Number(limit.value),automation:{mode:mode.value,start_at:when?Date.parse(when)/1000:null,
    fallback:q('#run-fallback').value||null,memory:q('#run-use-memory').checked,
    criteria:q('#run-criteria').value.split('\n').map(t=>t.trim()).filter(Boolean)}};
  }
  const report=q('#run-report'),review=q('#review-state');
  if(review)review.insertAdjacentHTML('afterend','<section id="run-confirm" class="run-options" hidden></section>');
  const panel=q('#run-confirm');
  let last='';
  function render(state,canEdit){
   report.hidden=!state;
   append.hidden=!state?.review?.summary;
   if(!state)return;
   const options=state.automation||{},items=options.criteria||[];
   const usage=(state.usage||[]).map(r=>esc(r.tool)+' '+esc(r.model||'기본')+' · '+r.count+'회 / '+Math.round(r.seconds||0)+'초 / 실패 '+r.failures+'회'+
    (r.tool==='validator'?'':r.measured?' · 입력 '+r.inputs.toLocaleString()+' / 출력 '+r.outputs.toLocaleString()+' 토큰 ('+r.measured+'회 보고)':' · 토큰 미보고'));
   const events=(options.events||[]).map(r=>'<li>'+esc(new Date(r.at).toLocaleTimeString())+' '+esc(r.message)+'</li>');
   const extra=state.followup;
   const observed=(extra?.observations||[]).map(p=>{
    if(p.steps)return '<p>'+esc(p.path)+' · '+esc(p.title)+'</p><small>'+
      p.steps.map(s=>esc(s.action)+' → '+esc(s.result)).join('<br>')+'</small>';
    const steps=p.clicks.map(s=>s.question+'번 클릭 → 보이는 답변 '+(s.visible.map((v,i)=>v?(i+1)+'번':'').filter(Boolean).join(', ')||'없음'));
    return '<p>'+esc(p.path)+' · '+p.questions.map((t,i)=>(i+1)+'. '+esc(t)).join(' / ')+'</p><small>'+steps.join('<br>')+'</small>';
   }).join('');
   report.innerHTML='<b>'+esc(modes[options.mode]||modes.assisted)+(options.mode==='night'?' 작업 보고서':' 진행')+'</b>'+
    (state.scheduled?'<p>예약 대기 · '+esc(new Date(options.start_at*1000).toLocaleString())+'</p>':'')+
    '<p>자동 수정 '+state.retries+' / '+state.max_retries+'회 · 실행 '+(state.attempts||[]).length+' / '+state.max_runs+'회</p>'+
    (usage.length?'<small>담당별 누적 실행 시간</small><p>'+usage.join('<br>')+'</p>':'')+
    (state.undone_at?'<p>원본 반영을 되돌렸습니다.</p>':'')+
    (events.length?'<ul>'+events.join('')+'</ul>':'')+
    (observed?'<h4>Chrome 추가 검증'+(extra.digest!==state.verified_digest?' (이후 코드가 바뀜)':'')+'</h4>'+observed:'')+
    chromeSuiteView(state,esc)+
    (items.length?'<p>완료 조건 검증 '+(state.criteria_check?.digest===state.verified_digest?state.criteria_check?.items.filter(v=>v==='verified').length||0:0)+' / '+items.length+'개 · 변경·검증 탭에서 확인</p>':'')+
    (state.review?.summary?'<p>'+esc(state.review.summary)+'</p>':'');
   if(!panel)return;
   const key=JSON.stringify([state.id,state.status,state.verified_digest,state.criteria_check,state.undone_at,canEdit]);
   if(key===last)return;
   last=key;
   const editable=state.status==='awaiting_approval'&&canEdit;
   const values=state.criteria_check?.digest===state.verified_digest?state.criteria_check?.items||[]:[];
   const checks=state.review?.checks?.length===items.length&&['awaiting_approval','applied'].includes(state.status)?state.review.checks:[];
   const evidence=i=>checks[i]?'<small>AI '+({verified:'검증 완료',implemented:'구현 확인',pending:'미확인'})[checks[i].status]+' · '+esc(checks[i].evidence)+'</small>':'';
   panel.innerHTML=items.length?'<h3>완료 조건</h3><p class="hint">AI 근거를 검토한 뒤 직접 확인한 상태를 선택하세요.</p>'+items.map((t,i)=>'<label>'+esc(t)+evidence(i)+'<select '+(editable?'':'disabled')+'>'+['미확인','구현 확인','검증 완료'].map((name,j)=>{
     const value=['pending','implemented','verified'][j];
     return '<option value="'+value+'" '+(values[i]===value?'selected':'')+'>'+name+'</option>';
   }).join('')+'</select></label>').join('')+(editable?'<button type="button" data-save>확인 결과 저장</button>':''):'';
   if(state.status==='applied'&&state.applied_sha256&&!state.undone_at&&canEdit)
     panel.insertAdjacentHTML('beforeend','<button type="button" data-undo>이번 원본 반영 되돌리기</button>');
   panel.hidden=!panel.innerHTML;
  }
  if(panel)panel.onclick=e=>{
   const state=getState();
   if(!state||!e.target.matches('button'))return;
   const undo=e.target.hasAttribute('data-undo');
   if(undo&&!confirm('이번에 반영한 변경을 원본에서 제거할까요? 작업본은 유지됩니다.'))return;
   const payload=undo?{action:'undo',sha256:state.applied_sha256}:{action:'criteria',digest:state.verified_digest,items:[...panel.querySelectorAll('select')].map(n=>n.value)};
   act(()=>api('execution/flow-action/'+state.id,'POST',payload),'#review-error');
  };
  return {render,options};
 }
 return {mount,chromeSuiteView};
})();

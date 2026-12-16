'use strict';
const WorkspacePolicies = (() => {
 let generation=0;
 async function mount({api,esc,projects,task,board}) {
  const token=++generation,host=document.querySelector('#policy-panel');if(!host)return;
  const local=projects;let selected=task?.board_id||board||local[0]?.id,request=0;
  const alive=()=>token===generation&&host.isConnected;
  function message(text){const box=host.querySelector('[role="status"]');if(box)box.textContent=text;}
  const roleNames={preparation:'작업 준비',plan:'설계',code:'구현',validate:'검증 명령',browser:'브라우저 확인',test:'테스트',review:'검수'};
  const toolNames={claude:'Claude Code',codex:'Codex',ollama:'Ollama',validator:'검증 프로그램'};
  const checkNames={match:'고정 규칙과 일치',mismatch:'불일치',missing:'기록 없음',delivered:'전달 확인',no_rules:'추가 본문 없음',not_applicable:'해당 없음',not_recorded:'전달 기록 없음',not_sent:'전송 완료 미확인',before_approval:'승인 전 단계',approved_plan_delivered:'승인한 계획 전달',not_delivered:'계획 전달 미확인',root:'첫 작업본',continued:'같은 작업본',broken:'연결 불일치',read_only:'읽기 전용'};
  function check(value){return '<span class="tag '+(['mismatch','broken','not_delivered'].includes(value)?'attention':['match','delivered','approved_plan_delivered','continued'].includes(value)?'done':'')+'">'+esc(checkNames[value]||'기록 없음')+'</span>';}
  function renderEvidence(data){
   const box=host.querySelector('#policy-evidence'),summary=data.summary||{},runs=data.runs||[];
   const verdict=value=>value===true?'기록 일치':value===false?'확인 필요':'판단할 기록 없음';
   const tone=value=>value===true?'done':value===false?'attention':'';
   box.innerHTML='<div class="row between"><h3>실행에 전달한 근거</h3><span class="tag">담당 도구 전환 '+esc(summary.switches||0)+'회</span></div><p class="hint">'+esc(new Date().toLocaleTimeString('ko-KR'))+' 기준 · 새 실행 뒤에는 적용 기록을 새로고침하세요.</p><div class="policy-evidence-summary">'+[['규칙 고정',summary.policy_consistent],['공통 본문 전달',summary.delivery_consistent],['승인한 계획',summary.plan_consistent],['작업본 연결',summary.workspace_consistent]].map(([label,value])=>'<div><small>'+label+'</small><b class="'+tone(value)+'">'+verdict(value)+'</b></div>').join('')+'</div><p class="hint">실행기가 저장한 전달 기록입니다. AI가 모든 업무 규칙을 준수했다는 판정은 아닙니다. 과거 실행에 기록이 없으면 확인된 것으로 표시하지 않습니다.</p>'+(runs.length?'<details class="policy-run-evidence"'+([summary.policy_consistent,summary.delivery_consistent,summary.plan_consistent,summary.workspace_consistent].some(v=>v===false)?' open':'')+'><summary>단계별 전달 기록 '+runs.length+'개</summary><div class="table-wrap"><table class="data-table"><thead><tr><th>단계·담당</th><th>규칙</th><th>본문 전달</th><th>계획</th><th>작업본</th></tr></thead><tbody>'+runs.map(r=>'<tr><td><b>'+esc(r.tool==='validator'?'검증 명령':roleNames[r.role]||r.role)+'</b><br>'+esc(toolNames[r.tool]||r.tool)+'<br><small>'+esc(r.tool==='validator'?'모델 호출 없음':r.model||'도구 기본 모델')+'</small>'+(r.switched&&r.handoff_from?'<div class="hint">'+esc(toolNames[r.handoff_from.tool]||r.handoff_from.tool)+'에서 전환</div>':'')+'</td><td>'+(r.policy_version!=null?'<small>v'+esc(r.policy_version)+'</small><br>':'')+check(r.policy_check)+'</td><td>'+check(r.delivery_check)+'</td><td>'+(r.plan_revision!=null?'<small>계획 v'+esc(r.plan_revision)+'</small><br>':'')+check(r.plan_check)+'</td><td>'+check(r.workspace_check)+'</td></tr>').join('')+'</tbody></table></div></details><details class="section-gap"><summary>검사에 사용한 식별값</summary>'+runs.map(r=>'<details class="policy-run-ids"><summary>'+esc((roleNames[r.role]||r.role)+' · '+(toolNames[r.tool]||r.tool)+' · '+r.id.slice(0,8))+'</summary><dl class="key-values"><dt>실행 ID</dt><dd>'+esc(r.id)+'</dd><dt>규칙 SHA256</dt><dd>'+esc(r.policy_sha256||'기록 없음')+'</dd><dt>프롬프트 SHA256</dt><dd>'+esc(r.prompt_sha256||'기록 없음')+'</dd><dt>계획 SHA256</dt><dd>'+esc(r.plan_sha256||'기록 없음')+'</dd><dt>인계 SHA256</dt><dd>'+esc(r.handoff_sha256||'기록 없음')+'</dd></dl></details>').join('')+'</details>':'<p class="hint">아직 실행 기록이 없습니다. 실행을 시작하면 담당별 적용 근거가 표시됩니다.</p>');
   if(data.enforcement?.deterministic?.length){
    const guards=document.createElement('details');guards.className='section-gap';
    guards.innerHTML='<summary>실행기가 검사하는 항목</summary><ul>'+data.enforcement.deterministic.map(item=>'<li>'+esc(item.label)+'</li>').join('')+'</ul><p class="hint">'+esc(data.enforcement.advisory||'')+'</p>';
    box.append(guards);
   }
   if(data.complete===false){
    const note=document.createElement('p');note.className='hint';note.textContent='전체 '+data.runs_total+'개 실행으로 요약을 계산했습니다. 아래 상세 목록은 최근 '+runs.length+'개입니다.';box.querySelector('.policy-evidence-summary').after(note);
   }
  }
  async function loadEvidence(current){
   const box=document.createElement('section');box.id='policy-evidence';box.className='section-gap';box.innerHTML='<h3>실행에 전달한 근거</h3><p class="hint">기록을 확인하고 있습니다…</p>';host.querySelector('#policy-current').after(box);
   try{const data=await api('execution/task-evidence?task='+encodeURIComponent(task.id));if(current())renderEvidence(data);}
   catch(error){if(current())box.innerHTML='<h3>실행에 전달한 근거</h3><p class="hint">'+(error.status===404||error.status===400?'서버 업데이트 후 전달 기록을 확인할 수 있습니다. 현재 규칙 본문만으로 실행 전달을 확인할 수는 없습니다.':esc(error.message))+'</p>';}
  }
  async function show(){
   if(!alive())return;
   const currentRequest=++request,boardId=selected;
   const current=()=>alive()&&currentRequest===request&&selected===boardId;
   host.innerHTML='<h2>'+(task?'이 작업에 적용하는 규칙':'프로젝트 공통 규칙')+'</h2><p>프로젝트의 기존 지침(AGENTS.md·CLAUDE.md 등)을 가져와 검토한 공통 본문(commons.md)을 새 작업에 적용합니다. 원본 문서는 바꾸지 않고, 실행을 시작한 작업은 시작 당시의 버전을 유지합니다.</p>'+(task||board?'':'<label>프로젝트 <select id="policy-project">'+local.map(p=>'<option value="'+esc(p.id)+'" '+(p.id===selected?'selected':'')+'>'+esc(p.name)+(p.device_id?' · 원격':'')+'</option>').join('')+'</select></label>')+'<p role="status">규칙을 확인하고 있습니다…</p><div id="policy-current"></div><div id="policy-draft"></div>';
   if(!selected){message('등록된 Main 프로젝트가 없습니다. 프로젝트를 먼저 등록하세요.');return;}
   try{
    const [pinned,{policy,pending_draft:waiting}]=await Promise.all([task?api('execution/task-policy?task='+task.id):Promise.resolve({policy:null}),api('execution/policies?board='+encodeURIComponent(boardId))]);if(!current())return;
    const active=pinned.policy||policy;
    const changed=!!(pinned.policy&&policy&&pinned.policy.sha256!==policy.sha256),newVersion=!!(pinned.policy&&policy&&pinned.policy.version!==policy.version);
    const version=p=>p?'v'+p.version+(p.version===0?' · 기본 제약만':''):'승인된 규칙 없음';
    host.querySelector('#policy-current').innerHTML='<div class="policy-overview"><div><small>'+(pinned.policy?'이 작업에 고정됨':'다음 실행에 적용')+'</small><strong>'+esc(version(active))+'</strong><span class="hint">'+(pinned.policy?'담당을 바꿔도 이 규칙 버전을 유지합니다.':'첫 실행을 시작할 때 작업에 고정합니다.')+'</span></div>'+(task?'<div><small>프로젝트 최신 규칙</small><strong>'+esc(version(policy))+'</strong><span class="hint">새로 실행을 시작하는 작업에 적용합니다.</span></div>':'')+'</div>'+(newVersion?'<p class="policy-version-note" role="note">프로젝트는 v'+esc(policy.version)+'으로 갱신됐습니다. '+(changed?'이 작업은 기존 v'+esc(pinned.policy.version)+' 본문을 계속 사용합니다.':'본문은 같으며 이 작업의 고정 버전은 유지합니다.')+' 자동으로 교체하지 않습니다.</p>':'')+(active?'<details class="section-gap"><summary>적용 본문·원본 목록</summary><p class="hint policy-hash">SHA256 '+esc(active.sha256)+'</p><pre class="policy-text">'+esc(active.body||'추가 공통 본문 없음')+'</pre><ul>'+(active.sources||[]).map(s=>'<li>'+esc(s.path)+'</li>').join('')+'</ul></details>':'')+'<div class="policy-boundaries section-gap"><div><h3>프로그램이 제한하는 것</h3><p>작업본 안에서 수정 · 확인 후 원본 반영 · 프로그램 검증의 네트워크 차단</p></div><div><h3>AI가 따르는 공통 본문</h3><p>업무·코딩 규칙을 담당에게 전달합니다. 별도 검사로 연결하지 않은 자연어 규칙까지 자동 준수한다고 보장하지 않습니다.</p></div></div><div class="actions section-gap">'+(!task?'<button type="button" id="policy-import">기존 지침 가져오기·초안 만들기</button>':'<a class="text-link" href="/#project/'+esc(selected)+'/method">프로젝트 규칙 관리 →</a> <button type="button" id="policy-refresh" class="quiet">적용 기록 새로고침</button>')+'</div>';
    if(active?.body){
     const download=document.createElement('button');download.type='button';download.id='policy-download';download.textContent='commons.md 내려받기';
     download.addEventListener('click',()=>{
      const url=URL.createObjectURL(new Blob([active.body],{type:'text/markdown;charset=utf-8'}));
      const link=document.createElement('a');link.href=url;link.download='commons.md';document.body.append(link);link.click();link.remove();setTimeout(()=>URL.revokeObjectURL(url),1000);
      message('승인된 본문을 내려받았습니다. 프로젝트 파일은 변경하지 않았습니다.');
     });
     host.querySelector('#policy-current').append(download);
    }
    message(pinned.policy?'실행을 시작할 때 고정한 규칙입니다. 모델마다 별도 본문을 만들지 않습니다.':'실제 저장된 규칙입니다. AI 실행은 이 화면에서 시작하지 않습니다.');
    if(waiting&&!task){
     const note=document.createElement('div');note.className='callout attention';note.innerHTML='<div><h3>승인하지 않은 규칙 초안이 있습니다</h3><p>승인하거나 버릴 때까지 이 프로젝트의 새 작업은 실행되지 않습니다. 버려도 원본 문서는 바뀌지 않습니다.</p><div class="actions"><button type="button" id="policy-discard">초안 버리기</button></div></div>';
     host.querySelector('#policy-current').append(note);
     note.querySelector('button').addEventListener('click',e=>discard(e.target,boardId));
    }
    host.querySelector('#policy-refresh')?.addEventListener('click',show);
    host.querySelector('#policy-project')?.addEventListener('change',e=>{selected=e.target.value;show();});
    host.querySelector('#policy-import')?.addEventListener('click',async e=>{
     e.target.disabled=true;message('규칙 원본과 참조를 확인하고 있습니다…');
     try{const draft=await api('execution/policy-preview','POST',{board_id:boardId});if(!current())return;await show();if(!alive()||selected!==boardId)return;renderDraft(draft);message('초안을 검토하고 충돌을 정리한 뒤 승인하세요.');}
     catch(error){if(current())message(error.message);}finally{if(e.target.isConnected)e.target.disabled=false;}
    });
    if(task)await loadEvidence(current);
   }catch(error){if(current())message(error.message);}
  }
  async function discard(button,boardId){
   button.disabled=true;
   try{await api('execution/policy-discard','POST',{board_id:boardId});if(alive()){await show();message('초안을 버렸습니다. 새 작업을 실행할 수 있습니다.');}}
   catch(error){if(alive()){message(error.message);button.disabled=false;}}
  }
  function renderDraft(draft){
   const blocked=draft.issues.some(i=>['missing','outside','cycle','symlink','limit','encoding'].includes(i.kind));
   host.querySelector('#policy-draft').innerHTML='<form id="policy-approval" class="section-gap"><h3>commons.md 통합 초안</h3><ul>'+draft.issues.map(i=>'<li>'+esc(i.path)+' — '+esc(i.message)+'</li>').join('')+'</ul><details><summary>기존 승인본과 비교</summary><pre class="policy-text">'+esc(draft.diff||'변경 없음')+'</pre></details><label>승인할 공통 본문<textarea name="body" required rows="14">'+esc(draft.body)+'</textarea></label><label class="policy-confirm"><input name="ack" type="checkbox" required>원본 목록과 서로 다른 규칙을 검토하고 위 본문으로 통합합니다.</label><button type="submit" '+(blocked?'disabled':'')+'>새 규칙 버전 승인</button>'+(blocked?'<p>참조 오류를 수정한 뒤 다시 가져오세요.</p>':'')+'</form>';
   host.querySelector('#policy-approval').addEventListener('submit',async e=>{
    e.preventDefault();const form=e.target;if(!form.reportValidity())return;
    const button=form.querySelector('button[type="submit"]');button.disabled=true;
    try{await api('execution/policy-approve','POST',{draft_id:draft.id,body:form.elements.body.value,acknowledged:form.elements.ack.checked,...(draft.device_id?{device_id:draft.device_id}:{})});if(alive()){await show();message('새 규칙 버전을 승인했습니다. 원본 문서는 변경하지 않았습니다.');}}
    catch(error){if(alive()){message(error.message);button.disabled=false;}}
   });
  }
  await show();
 }
 return {mount};
})();

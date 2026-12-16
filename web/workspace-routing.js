'use strict';
const WorkspaceRouting=(()=>{
 async function mount({api,esc,task}){
  const host=document.querySelector('#routing-panel');if(!host)return;
  const names={plan:'설계',code:'구현',test:'테스트',review:'검수'};
  host.innerHTML='<h2>이 작업의 도구 구성</h2><p>보통은 AI 작업 준비가 검증된 도구를 자동으로 고릅니다. 특정 기능을 반드시 쓰게 하려면 여기에서 직접 고정하세요. 확인되지 않은 조합은 대기하며, 시험용 선택은 별도로 표시합니다.</p><div id="routing-result"></div><p role="status"></p><form id="routing-form"><label>필수 기능을 수행할 역할<select name="role">'+Object.entries(names).map(([id,name])=>'<option value="'+id+'">'+name+'</option>').join('')+'</select></label><label>필수 기능 (쉼표 구분)<input name="required" placeholder="accessibility,review" required></label><label>선택 기준<select name="preference"><option value="quality">품질 우선</option><option value="balanced">균형</option><option value="cost">비용 우선</option></select></label><label><input type="checkbox" name="auth">선택한 담당 도구에 로그인되어 있습니다.</label><details class="advanced"><summary>고급 설정 · 호스트 버전과 권한</summary><fieldset><legend>확인할 호스트 버전 · 현재 역할·모델</legend>'+Object.entries(task.roles).map(([role,assignment])=>'<label>'+esc(names[role])+' · '+esc(assignment.tool)+' / '+esc(assignment.model)+'<input data-host-version="'+role+'" placeholder="설치된 CLI 버전"></label>').join('')+'</fieldset><label>허용 권한 (쉼표 구분)<input name="permissions" value="project.read"></label></details><label><input type="checkbox" name="delegation">필요한 기능을 다른 역할 담당에게 위임할 수 있습니다.</label><label><input type="checkbox" name="trial">대표 과제 미검증 도구를 이번 시험 작업에서만 사용합니다.</label><button type="submit">후보와 선택 이유 확인</button></form>';
  const message=text=>{if(host.isConnected)host.querySelector('[role="status"]').textContent=text;};
  function show(manifest,saved){
   const result=host.querySelector('#routing-result');if(!result)return;
   result.innerHTML='<h3>'+(saved?'저장한 실행 구성':manifest.ready?'구성 준비 완료':'필수 기능 확인 필요')+'</h3><p>'+(manifest.trial?'시험용 구성 · 대표 과제 성공을 보장하지 않습니다.':'검증 이력을 통과한 구성')+'</p><ul>'+manifest.selections.map(s=>'<li>'+esc(s.name)+' '+esc(s.version)+' → '+esc(names[s.role])+' · '+esc(s.reason)+'</li>').join('')+manifest.waiting.map(w=>'<li>대기: '+esc(names[w.role])+' / '+esc(w.capability)+'</li>').join('')+'</ul><details><summary>제외한 후보</summary><ul>'+manifest.excluded.map(x=>'<li>'+esc(x.release_id)+' · '+esc(x.reason)+'</li>').join('')+'</ul></details>'+(!saved&&manifest.ready?'<button type="button" id="routing-save">이 작업에 구성 저장</button>':'');
   result.querySelector('#routing-save')?.addEventListener('click',async e=>{e.target.disabled=true;try{const value=await api('execution/routing-configure','POST',manifest.request);if(host.isConnected){show(value,true);message('구성을 저장했습니다. 실행 시작 후에는 변경할 수 없습니다.');}}catch(error){message(error.message);if(e.target.isConnected)e.target.disabled=false;}});
  }
  host.querySelector('#routing-form').addEventListener('submit',async e=>{
   e.preventDefault();const form=e.target;if(!form.reportValidity())return;const v=new FormData(form),role=v.get('role'),combinations={};
   for(const input of form.querySelectorAll('[data-host-version]')){const id=input.dataset.hostVersion;if(!input.value.trim()||(!v.has('delegation')&&id!==role))continue;combinations[id]={host:task.roles[id].tool,host_version:input.value.trim(),model:task.roles[id].model||'default',device:'main',auth:v.has('auth')?'configured':'missing',permissions:v.get('permissions').split(',').map(s=>s.trim()).filter(Boolean)};}
   const request={task_id:task.id,required:v.get('required').split(',').map(s=>s.trim()).filter(Boolean).map(capability=>({role,capability})),preference:v.get('preference'),combinations,allow_delegation:v.has('delegation'),trial:v.has('trial')};
   const button=form.querySelector('button');button.disabled=true;
   try{const manifest=await api('execution/routing-preview','POST',request);if(host.isConnected)show(manifest,false);message('선택 이유와 미검증 항목을 확인하세요.');}catch(error){message(error.message);}finally{button.disabled=false;}
  });
  try{const {hosts}=await api('execution/tool-overview');if(host.isConnected)for(const input of host.querySelectorAll('[data-host-version]')){const version=hosts[task.roles[input.dataset.hostVersion].tool];if(version&&!input.value)input.value=version;}}catch{}
  try{const {manifest}=await api('execution/task-manifest?task='+task.id);if(host.isConnected&&manifest)show(manifest,true);}catch(error){message(error.message);}
 }
 return {mount};
})();

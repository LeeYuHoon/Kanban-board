'use strict';
/* Toolbox · in use. The list, each tool's state and the next action come first;
   version pins, permissions and entry points live under "고급 설정". */
const WorkspaceTools=(()=>{
 async function mount({api,esc,catalog,toolName={claude:'Claude Code',codex:'Codex',ollama:'Ollama'}}){
  const host=document.querySelector('#tools-panel');if(!host)return;
  const labels={passed:'확인됨',failed:'실패',unsupported:'미지원',unverified:'미검증',expired:'만료 · 다시 확인 필요'};
  const kinds={skill:'문서형 스킬',script:'스크립트',mcp:'MCP 서버',plugin:'Claude 문서형 플러그인',source:'일반 소스'};
  const stageNames={metadata:'설치 파일',connection:'연결',task:'대표 과제'};
  const tone=status=>status==='passed'?'done':status==='unverified'?'':'attention';
  let data=null,legacy=false,defaults=null,busy=false,roleChosen=false;
  host.innerHTML='<h2>사용 중인 도구</h2><p>작업에 쓸 수 있는 도구와 지금 필요한 행동입니다. 설치·연결·대표 과제 검증은 서로 다른 단계이며, 세 단계가 모두 확인된 도구만 AI 작업 준비가 자동으로 배정합니다. 등록이나 켜기만으로 스크립트가 실행되지는 않습니다.</p><p role="status" class="tool-message"></p><div class="tool-context"><label>확인 기준 담당<select id="tool-role" aria-label="확인 기준 담당"></select></label><p class="hint" id="tool-context-note"></p></div><div id="tool-list" class="section-gap"></div><details class="advanced section-gap"><summary>고급 설정 · 확인 조합 직접 지정</summary><p class="hint">도구 검증은 호스트 버전·모델·권한 조합마다 따로 기록됩니다. 기본값은 위에서 고른 담당과 설치된 CLI 버전에서 채웁니다. 실제 값과 다를 때만 고치세요.</p><form id="tool-combination"><label>호스트<select name="host"><option value="claude">Claude Code</option><option value="codex">Codex</option><option value="ollama">Ollama</option></select></label><label>호스트 버전<input name="host_version" required placeholder="설치된 CLI 버전"></label><label>모델 ID<input name="model" required placeholder="기본 모델은 default"></label><label>컴퓨터<input name="device" value="main" required></label><label>인증 상태<select name="auth"><option value="configured">설정됨</option><option value="missing">미설정</option><option value="not-required">필요 없음</option></select></label><label>허용 권한 (쉼표 구분)<input name="permissions" value="project.read"></label></form></details><details class="advanced"><summary>고급 설정 · 검토한 로컬 도구 버전 등록</summary><p class="hint">직접 검토한 폴더를 고정 버전으로 복사해 등록합니다. 파일은 실행하지 않습니다. 새 계정 연결이나 네트워크 권한은 만들지 않습니다.</p><form id="tool-register"><label>검토한 도구 폴더<input name="directory" required placeholder="/Users/me/Tools/review-skill"></label><div class="row"><label>이름<input name="name" required pattern="[a-zA-Z0-9_.-]+" placeholder="review-skill"></label><label>버전<input name="version" required placeholder="1.0.0"></label></div><label>종류<select name="kind"><option value="skill">문서형 스킬</option><option value="script">스크립트</option><option value="mcp">MCP</option><option value="plugin">Claude 문서형 플러그인</option><option value="source">일반 소스</option></select></label><label>출처<input name="source" required placeholder="저장소 URL 또는 출처 설명"></label><label>라이선스<input name="license" required placeholder="MIT / 사내 사용 허용"></label><label>지원 호스트 (쉼표 구분)<input name="hosts" required value="claude,codex"></label><label>제공 기능 (쉼표 구분)<input name="capabilities" required placeholder="review,accessibility"></label><label>필요 권한 (쉼표 구분)<input name="permissions" value="project.read"></label><label>고정 의존 도구 ID (쉼표 구분)<input name="dependencies"></label><label>진입점 JSON 배열 · 스크립트 연결 시험에만 사용<input name="entrypoint" value="[]" placeholder=\'["python3","probe.py"]\'></label><button type="submit">이 버전 등록</button></form></details>';
  const q=s=>host.querySelector(s),form=q('#tool-combination');
  const message=text=>{if(host.isConnected)q('.tool-message').textContent=text;};
  const list=value=>value.split(',').map(x=>x.trim()).filter(Boolean);
  const roleNames={plan:'설계',code:'구현',test:'테스트',review:'검수'};
  function fillCombination(){
   const role=q('#tool-role').value,a=defaults?.roles[role];if(!a)return;
   const version=data?.hosts?.[a.tool];form.elements.host.value=a.tool;form.elements.host_version.value=version||'';form.elements.model.value=a.model||'default';
   form.elements.auth.value=a.tool==='ollama'?'not-required':catalog?.tools[a.tool]?.error?'missing':'configured';
   q('#tool-context-note').textContent=legacy?'서버 업데이트 필요 · 설치된 CLI 버전을 자동으로 읽지 못합니다. 고급 설정에서 호스트 버전을 직접 입력하세요.':version?toolName[a.tool]+' '+version+' · '+(a.model||'기본 모델')+' 조합으로 확인합니다. 기본 팀의 '+roleNames[role]+' 담당과 같은 조합이어야 자동 배정에 쓰입니다.':toolName[a.tool]+' CLI 버전을 확인하지 못했습니다. 설치 상태를 확인하거나 고급 설정에서 버전을 입력하세요.';
  }
  function assignment(){return defaults?.roles[q('#tool-role').value];}
  function readyFor(t,role=q('#tool-role').value){const a=defaults?.roles[role];if(!a||!t.hosts.includes(a.tool)||!['skill','plugin','mcp'].includes(t.kind))return false;
   if(t.kind==='mcp'&&!(t.permissions||[]).includes('project.read'))return false;
   if((a.additional||[]).some(m=>m.tool!==a.tool||m.model!==a.model))return false;
   const allowed=role==='code'?['project.read','project.write']:['project.read'];
   return (t.ready_combinations||[]).some(c=>c.host===a.tool&&c.model===(a.model||'default')&&(c.permissions||[]).every(p=>allowed.includes(p))&&(t.permissions||[]).every(p=>(c.permissions||[]).includes(p)));
  }
  function supportedRole(t){return Object.keys(defaults?.roles||{}).find(r=>readyFor(t,r))||Object.keys(defaults?.roles||{}).find(r=>t.hosts.includes(defaults.roles[r].tool));}
  function action(t){
   
   if(!t.enabled)return ['꺼져 있음','사용하려면 켜세요. 진행 중인 작업의 고정 구성은 바뀌지 않습니다.'];
   const a=assignment();if(a&&!t.hosts.includes(a.tool))return ['담당 변경 필요','선택한 '+toolName[a.tool]+'는 이 도구가 지원하지 않습니다. 지원하는 담당을 선택하세요.'];
   if(!t.ready_combinations)return ['조합 상태 미확인','서버 업데이트 후 선택한 담당의 검증 상태를 확인할 수 있습니다. 검증 기록 보기에서 직접 확인하세요.'];
   if(readyFor(t))return ['사용 준비됨','선택한 담당의 호스트·모델·권한 조합에서 검증됐습니다. 새 작업 준비에서 배정할 수 있습니다.'];
   if(!['skill','plugin','mcp'].includes(t.kind))return ['직접 연결 필요','이 종류는 자동 배정을 지원하지 않습니다. 검토한 기능을 프로젝트에 직접 연결해야 합니다.'];
   if((a?.additional||[]).some(m=>m.tool!==a.tool||m.model!==a.model))return ['담당별 확인 필요','이 단계는 서로 다른 도구·모델이 함께 검토합니다. 단계 공통 도구로 자동 배정되지 않습니다.'];
   return ['선택 조합 미검증','이 담당의 호스트·모델·권한 조합에서 설치·연결·대표 과제 검증이 모두 필요합니다. 다른 조합의 통과 기록은 대신 사용하지 않습니다.'];
  }
  function draw(){
   const tools=data.tools;
   q('#tool-list').innerHTML=(legacy?'<p class="unsupported">서버 업데이트 필요 · 실행 중인 서버가 이전 버전이라 도구별 검증 상태 요약과 CLI 버전을 불러올 수 없습니다. 등록·켜기·조합별 확인은 그대로 쓸 수 있습니다.</p>':'')+(tools.length?tools.map(t=>{const [state,next]=action(t),target=supportedRole(t);return '<article class="tool-card" data-release="'+esc(t.id)+'"><div class="row between"><h3>'+esc(t.name)+' <small>'+esc(t.version)+' 고정</small></h3><span class="tag '+(state==='사용 준비됨'?'done':state==='꺼져 있음'?'':'attention')+'">'+state+'</span></div><p>'+esc(kinds[t.kind]||t.kind)+' · '+esc(t.hosts.map(h=>toolName[h]||h).join(' / '))+' 지원 · 기능 '+esc((t.capabilities||[]).join(', ')||'미기재')+'</p><div class="tool-stages">'+(t.checks?Object.entries(stageNames).map(([stage,name])=>'<span class="tag '+tone(t.checks[stage].status)+'" title="'+esc(t.checks[stage].evidence||'')+'">'+'최근 '+name+' · '+esc(labels[t.checks[stage].status]||t.checks[stage].status)+'</span>').join(''):'')+'<span class="tag '+(t.enabled?'done':'')+'">'+(t.enabled?'설치 · 사용 중':'설치 · 꺼짐')+'</span></div><p class="tool-next"><b>필요한 행동</b> '+esc(next)+'</p><div class="actions"><button type="button" data-tool-action="install" data-enabled="'+(!t.enabled)+'">'+(t.enabled?'끄기':'켜기')+'</button><button type="button" data-tool-action="connection">연결 확인</button><button type="button" class="quiet" data-tool-action="status">검증 기록 보기</button>'+(target&&target!==q('#tool-role').value?'<button type="button" class="quiet" data-tool-action="select-role" data-role="'+target+'">'+roleNames[target]+' 담당으로 확인</button>':'')+'</div><div class="tool-checks"></div><details class="advanced"><summary>기술 정보</summary><p>출처: '+esc(t.source)+' · 라이선스: '+esc(t.license)+'</p><p>필요 권한: '+esc((t.permissions||[]).join(', ')||'없음')+'</p><p class="policy-hash hint">SHA256 '+esc(t.digest)+'</p><button type="button" class="quiet small" data-tool-action="metadata">메타데이터만 다시 확인</button></details></article>';}).join(''):'<div class="empty"><h3>등록된 도구가 없습니다</h3><p>도구 없이도 기본 파일 읽기·편집과 검증 명령으로 작업을 진행합니다. 직접 검토한 도구가 있다면 아래 고급 설정에서 등록하거나, 추천 탭에서 후보를 찾아보세요.</p><a class="text-link" href="/#toolbox/recommended">추천 후보 보기 →</a></div>');
  }
  async function load(){
   try{data=await api('execution/tool-overview');legacy=false;}catch(error){if(error.status!==404&&error.status!==400)throw error;data={tools:(await api('execution/tools')).tools,hosts:{}};legacy=true;}
   if(!host.isConnected)return;
   if(!roleChosen&&defaults){const roles=Object.keys(defaults.roles),score=r=>data.tools.filter(t=>t.enabled).reduce((n,t)=>n+(readyFor(t,r)?10:t.hosts.includes(defaults.roles[r].tool)?1:0),0);q('#tool-role').value=roles.sort((a,b)=>score(b)-score(a))[0];roleChosen=true;}
   fillCombination();draw();
  }
  q('#tool-role').onchange=()=>{roleChosen=true;fillCombination();draw();};
  q('#tool-register').addEventListener('submit',async e=>{
   e.preventDefault();const f=e.target;if(!f.reportValidity())return;const values=Object.fromEntries(new FormData(f));const button=f.querySelector('button');button.disabled=true;
   try{const directory=values.directory;delete values.directory;for(const key of ['hosts','capabilities','permissions','dependencies'])values[key]=list(values[key]);values.entrypoint=JSON.parse(values.entrypoint);await api('execution/tool-register','POST',{directory,metadata:values});await load();message('도구 버전을 등록했습니다. 파일은 복사·고정되며 실행하지 않았습니다. 사용하려면 목록에서 켜세요.');}
   catch(error){message(error.message);}finally{button.disabled=false;}
  });
  host.addEventListener('click',async e=>{
   const button=e.target.closest('[data-tool-action]');if(!button||button.disabled||busy)return;const card=button.closest('[data-release]'),release_id=card.dataset.release,kind=button.dataset.toolAction;
   if(kind==='select-role'){q('#tool-role').value=button.dataset.role;roleChosen=true;fillCombination();draw();q('#tool-role').focus();return;}
   button.disabled=true;busy=true;
   try{if(kind==='install'){await api('execution/tool-install','POST',{release_id,enabled:button.dataset.enabled==='true'});await load();message('도구 사용 상태를 저장했습니다. 진행 중인 작업의 고정 구성은 유지됩니다.');}
   else{if(!form.checkValidity()){host.querySelector('details.advanced').open=true;form.reportValidity();message('확인 조합의 호스트 버전과 모델을 채워 주세요.');return;}const combination=Object.fromEntries(new FormData(form));const tool=data.tools.find(t=>t.id===release_id);combination.permissions=[...new Set([...list(combination.permissions),...(kind==='status'?[]:tool?.permissions||[])])];message('확인 중…');const checks=await api('execution/tool-check','POST',{release_id,combination,action:kind});if(!host.isConnected)return;if(kind!=='status')await load();const target=host.querySelector('[data-release="'+CSS.escape(release_id)+'"] .tool-checks');if(target)target.innerHTML='<p class="hint">'+esc(toolName[combination.host]||combination.host)+' '+esc(combination.host_version)+' · '+esc(combination.model)+' 조합의 기록</p>'+['metadata','connection','task'].map(stage=>'<p><b>'+stageNames[stage]+' · '+esc(labels[checks[stage].status]||checks[stage].status)+'</b> — '+esc(checks[stage].evidence)+'</p>').join('');message(kind==='status'?'이 조합의 검증 기록입니다.':'확인 결과를 기록했습니다. 대표 과제 검증은 별도입니다.');}}
   catch(error){message(error.message);}finally{busy=false;if(button.isConnected)button.disabled=false;}
  });
  try{defaults=await api('collaboration/defaults');if(!host.isConnected)return;q('#tool-role').innerHTML=Object.entries(defaults.roles).map(([role,a])=>'<option value="'+role+'">'+roleNames[role]+' · '+esc(toolName[a.tool]||a.tool)+' · '+esc(catalog?.tools[a.tool]?.models.find(m=>m.value===a.model)?.label||a.model||'기본 모델')+'</option>').join('');await load();}catch(error){message(error.message);}
 }
 return {mount};
})();

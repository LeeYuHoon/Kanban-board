'use strict';
/* 나의 작업실: shell, routing and the screens that are not owned by a feature module.
   Every list, count and status on these screens comes from the server; nothing is sample data. */
const $ = s => document.querySelector(s);
const $$ = s => [...document.querySelectorAll(s)];
const ROLE = {plan:'설계',code:'구현',test:'테스트',review:'검수'};
const TOOL = {claude:'Claude Code',codex:'Codex',ollama:'Ollama'};
const KIND = {project:'프로젝트',worktree:'작업본',temporary:'임시 폴더'};
const STATUS = {running:'진행 중',preparing:'준비 중',stopping:'중단 중',succeeded:'AI 응답 완료 · 미반영',failed:'실패',stopped:'중단됨',interrupted:'서버 종료로 중단',dispatching:'원격 확인 중',waiting_capacity:'실행 대기',paused:'일시정지',needs_model:'담당 선택 필요',awaiting_plan:'계획 확인 필요',awaiting_approval:'변경 확인 필요',applying:'반영 중',applied:'반영 완료',cancelled:'종료됨',needs_review:'반영 상태 확인 필요'};
const GRAPH_STATUS={ready:'분업 계획 준비',pending:'분업 대기',preparing:'분업 준비',running:'분업 실행 중',done:'하위 검증 완료',paused:'분업 일시정지',validating:'통합 검증 중',reviewing:'통합 검수 중',integration_failed:'통합 확인 필요',awaiting_apply:'통합 반영 대기',applied:'전체 반영 완료',cancelled:'분업 종료',needs_review:'통합 반영 상태 확인 필요'};
const ATTENTION = ['awaiting_plan','paused','needs_model','awaiting_approval','needs_review','failed','interrupted'];
const RUNNING = ['preparing','running','dispatching','waiting_capacity','stopping','applying'];
const FILTERS = [['all','전체 작업'],['running','실행 중'],['attention','내 확인 필요'],['done','완료']];
const TASK_TABS = [['progress','진행'],['chat','대화'],['review','변경·검증'],['runs','실행 이력'],['graph','분업·통합'],['tools','도구·규칙'],['terminal','터미널']];
const TOOLBOX_TABS = [['active','사용 중'],['recommended','추천'],['trials','비교 시험'],['updates','업데이트']];
const SETTINGS_TABS = [['team','기본 팀'],['computers','컴퓨터'],['integrations','연동'],['storage','저장 공간']];
const PROJECT_TABS = [['tasks','작업'],['pm','PM 보드'],['method','작업 방식·규칙'],['verify','검증 기준']];
const PRESETS = {python:['python3','-m','unittest','discover'],pytest:['pytest'],npm:['npm','test'],gradle:['gradle','test','--offline','--no-daemon'],gradlew:['./gradlew','test','--offline','--no-daemon']};
const PRESET_NAMES = {python:'Python unittest',pytest:'pytest',npm:'npm test',gradle:'Gradle (오프라인)',gradlew:'Gradle Wrapper (오프라인)',custom:'직접 지정'};
const stored = (key,fallback) => {try{const v=JSON.parse(sessionStorage.getItem(key));return v??fallback;}catch{return fallback;}};
const keep = (key,value) => {try{if(value==null)sessionStorage.removeItem(key);else sessionStorage.setItem(key,JSON.stringify(value));}catch{}};
const state = {defaults:null,catalog:null,mainCatalog:null,projects:[],devices:[],legacy:false,tasks:[],counts:null,total:0,next:null,filter:'all',search:'',homeProject:stored('workspace-home-project',''),attention:null,attentionAll:null,activity:null,boards:{},task:null,mounted:null,draft:stored('workspace-draft-v2',null),pre:{},archive:[],archiveSearch:'',projectSearch:'',projectWorktrees:false,projectLimit:60};
let routeToken=0, homeRequest=0, homeLoading=false, toastTimer, catalogTimer, homeTimer, searchTimer, modalReturn=null, newTaskId=null, flowRequestId=null;

const esc = value => String(value??'').replace(/[&<>"']/g,c=>({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;',"'":'&#39;'}[c]));
function validationText(value){try{const args=JSON.parse(value);if(!Array.isArray(args)||!args.length||args.some(x=>typeof x!=='string'||!x))return '명령 형식을 확인하세요';return args.map(x=>/^[\w./:=@-]+$/.test(x)?x:JSON.stringify(x)).join(' ');}catch{return '명령 형식을 확인하세요';}}
function validationEditor(value,custom=false){return '<div class="validation-editor"><div class="command-preview"><span>실행할 명령</span><code>'+esc(validationText(value))+'</code></div><details class="advanced"'+(custom?' open':'')+'><summary>명령 직접 편집</summary><label>실행 파일과 인수 (JSON 배열)<input name="validation" aria-label="검증 명령" spellcheck="false" value="'+esc(value)+'"></label><p class="hint">각 인수를 따로 적습니다. 예: ["npm","test","--","--runInBand"]. 셸 연산자(&amp;&amp;, |)는 실행하지 않습니다.</p></details></div>';}
function syncValidation(form){const editor=form.querySelector('.validation-editor');if(editor)editor.querySelector('code').textContent=validationText(form.elements.validation.value);}
const mark = tool => '<svg class="sym sym-'+esc(tool)+'" aria-hidden="true"><use href="#sym-'+esc(tool)+'"></use></svg>';
const modelName = a => state.catalog?.tools[a.tool]?.models.find(m=>m.value===a.model)?.label || a.model || '기본 모델 미확인';
const date = value => new Date(value).toLocaleString('ko-KR');
const board = id => state.projects.find(p=>p.id===id);
const projectName = id => board(id)?.name || '프로젝트 정보 없음';
const deviceLabel = b => b?.device_id?'Remote / '+(state.devices?.find(d=>d.id===b.device_id)?.alias||b.device_alias||b.device_id.slice(0,8)):'Main';
const kindOf = b => b?.kind || 'project';
const bytes = n => n>=1073741824?(n/1073741824).toFixed(1)+' GB':n>=1048576?(n/1048576).toFixed(1)+' MB':n>=1024?Math.round(n/1024)+' KB':Math.max(0,n||0)+' B';
function ago(value){const s=(Date.now()-new Date(value).getTime())/1000;if(!(s>=0))return date(value);if(s<60)return '방금';if(s<3600)return Math.floor(s/60)+'분 전';if(s<86400)return Math.floor(s/3600)+'시간 전';if(s<604800)return Math.floor(s/86400)+'일 전';return new Date(value).toLocaleDateString('ko-KR');}
function error(message=''){ $('#error').textContent=message; $('#error').hidden=!message; }
function toast(message){clearTimeout(toastTimer);$('#toast').textContent=message;$('#toast').hidden=false;toastTimer=setTimeout(()=>$('#toast').hidden=true,3500);}
async function api(path,method='GET',body){
 const timeout=({'daily-news/schedule':120000,'execution/discovery-assess':300000,'execution/discovery-stage':60000,'execution/trial-prepare':180000,'execution/attachment':60000})[path]||15000;
 const images=method!=='GET'&&path!=='execution/attachment'&&await WorkspaceImages.send(body,api);
 const response=await fetch('/api/'+path,{method,headers:{'Content-Type':'application/json'},body:body===undefined?undefined:JSON.stringify(body),signal:AbortSignal.timeout(images?Math.max(timeout,60000):timeout)});
 let value;try{value=await response.json();}catch{throw new Error('서버 응답을 읽지 못했습니다.');}
 if(!response.ok){const failure=new Error(value.error||'요청을 처리하지 못했습니다.');failure.status=response.status;throw failure;}
 return value;
}
/* Routes: page / id / tab. Earlier links keep working and are rewritten to the current address. */
function route(){
 let [page='home',a='',b='']=location.hash.slice(1).split('/');
 const legacy={discovery:'toolbox/recommended',evaluations:'toolbox/trials',tools:'toolbox/active',policies:'projects'}[page];
 if(legacy){history.replaceState(null,'','#'+legacy);[page,a,b]=[...legacy.split('/'),'',''];}
 if(page==='task'&&/^[0-9a-f]{32}$/.test(a))return {page,id:a,tab:TASK_TABS.some(t=>t[0]===b)?b:'progress'};
 if(page==='project'&&a)return {page,id:a,tab:PROJECT_TABS.some(t=>t[0]===b)?b:'tasks'};
 if(page==='toolbox')return {page,tab:TOOLBOX_TABS.some(t=>t[0]===a)?a:'active'};
 if(page==='settings')return {page,tab:SETTINGS_TABS.some(t=>t[0]===a)?a:'team'};
 if(page==='terminal')return {page,id:/^[0-9a-f]{32}$/.test(a)?a:''};
 if(page==='news')return {page,tab:['dev','design','marketing'].includes(a)?a:'dev',date:/^\d{4}-\d{2}-\d{2}$/.test(b)?b:''};
 if(['projects','archive','pm'].includes(page))return {page};
 return {page:'home'};
}
function navigate(hash){if(location.hash==='#'+hash)load();else location.hash=hash;}
function pageTitle(title,meta='',actions=''){return '<div class="heading"><div><h1>'+esc(title)+'</h1>'+(meta?'<p>'+esc(meta)+'</p>':'')+'</div><div class="heading-actions">'+actions+'</div></div>';}
function tabs(label,items,current,href){return '<nav class="tabs" aria-label="'+label+'">'+items.map(([id,name])=>'<a href="/#'+href(id)+'" data-tab="'+id+'"'+(id===current?' class="active" aria-current="page"':'')+'>'+name+'</a>').join('')+'</nav>';}
function needsServer(what){return '<p class="unsupported">서버 업데이트 필요 · 실행 중인 서버가 이전 버전이라 '+esc(what)+'을(를) 불러올 수 없습니다. 서버를 다시 시작하면 표시됩니다.</p>';}

/* ---------- status ---------- */
function phaseOf(t){if(t.phase)return t.phase;const s=t.flow_status||t.run_status;return RUNNING.includes(s)?'running':ATTENTION.includes(s)?'attention':t.flow_status==='applied'?'done':'ready';}
function taskStatus(t){return t.archived?'보관됨':GRAPH_STATUS[t.graph_status]||STATUS[t.flow_status]||STATUS[t.run_status]||'준비됨';}
function taskTone(t){return t.archived?'':({running:'running',attention:'attention',done:'done',ready:''})[phaseOf(t)];}
function taskHref(t){const s=t.flow_status||t.run_status;return 'task/'+t.id+(t.graph_status?'/graph':['awaiting_approval','needs_review','applied'].includes(s)?'/review':'');}
function taskCall(t){if(t.graph_status)return ['awaiting_apply','integration_failed','needs_review'].includes(t.graph_status)?'통합 확인 →':'분업 열기 →';const s=t.flow_status||t.run_status;return s==='awaiting_plan'?'계획 확인 →':s==='awaiting_approval'?'변경 확인 →':s==='needs_model'?'담당 선택 →':s==='needs_review'?'반영 상태 확인 →':['failed','interrupted','paused'].includes(s)?'상태 확인 →':'작업 열기 →';}
function miniTrack(t){const order=['plan','code','test','review'],stage=t.flow_stage==='preparation'?'plan':['validate','browser'].includes(t.flow_stage)?'test':t.flow_stage,index=order.indexOf(stage),done=phaseOf(t)==='done'||t.flow_status==='awaiting_approval';return '<div class="mini-track" aria-hidden="true">'+order.map((r,i)=>'<i class="'+(done||(index>i)?'done':index===i?(phaseOf(t)==='running'?'active':'current'):'')+'"></i>').join('')+'</div>';}

/* ---------- role editor (shared by the task form, the default team and resume) ---------- */
function modelChoices(tool){return state.catalog.tools[tool]?.models||[];}
function selectedModel(assignment){return modelChoices(assignment.tool).find(m=>m.value===assignment.model);}
function effortName(assignment){return state.catalog.effort_labels[assignment.effort||'medium']||assignment.effort;}
function roleRow(r,a,index=0){
 const key=index?r+'-'+index:r,label=ROLE[r]+(index?' '+(index+1):'');
 const models=modelChoices(a.tool), known=selectedModel(a), effort=a.effort||'medium';
 const efforts=known?[...known.efforts]:[effort];if(!efforts.includes(effort))efforts.push(effort);
 const onlyDefault=efforts.length===1&&efforts[0]==='default',noMedium=known&&!known.efforts.includes('medium')&&!onlyDefault;
 const options=models.map(m=>'<option value="'+esc(m.value)+'"'+(m.value===a.model?' selected':'')+'>'+esc(m.label)+'</option>').join('')+(!known?'<option value="'+esc(a.model)+'" selected>'+esc(a.model||'선택 안 함')+' · 이전 저장값</option>':'');
 return '<div class="role-row role-'+r+'" data-role="'+r+'" data-key="'+key+'" data-member="'+index+'"><div class="role-identity">'+mark(a.tool)+'<b>'+label+'</b></div><label>AI 도구<select name="'+key+'-tool" aria-label="'+label+' AI 도구">'+Object.keys(TOOL).map(t=>'<option value="'+t+'"'+(t===a.tool?' selected':'')+'>'+TOOL[t]+'</option>').join('')+'</select></label><label>모델<select name="'+key+'-model" aria-label="'+label+' 모델" title="'+esc(state.catalog.tools[a.tool]?.note||'')+'">'+options+'</select></label><label>추론 노력'+(noMedium?' <em class="effort-note">보통 미지원</em>':'')+'<select name="'+key+'-effort" aria-label="'+label+' 추론 노력"'+(onlyDefault?' disabled':'')+'>'+efforts.map(v=>'<option value="'+v+'"'+(v===effort?' selected':'')+'>'+esc(onlyDefault?'도구 기본값':state.catalog.effort_labels[v]+(known&&!known.efforts.includes(v)?' · 이전 설정':''))+'</option>').join('')+'</select></label><div class="role-action">'+(index?'<button type="button" class="quiet role-remove" data-role-remove="'+index+'" aria-label="'+label+' 담당 제거">제거</button>':'')+'</div></div>';
}
function roleGroup(r,a){const members=[a,...(a.additional||[])];return '<div class="role-group" data-role-group="'+r+'">'+members.map((m,i)=>roleRow(r,m,i)).join('')+(['test','review'].includes(r)?'<div class="role-group-actions"><span class="hint">'+members.length+'/4명 · 같은 결과물을 각자 독립 검토한 뒤 결과를 통합 · 동시 실행 한도 안에서 병렬</span><button type="button" class="quiet" data-role-add="'+r+'"'+(members.length>=4?' disabled':'')+'>＋ '+ROLE[r]+' 담당 추가</button></div>':'')+'</div>';}
function readRoleGroup(root,r){const rows=[...root.querySelectorAll('.role-row[data-role="'+r+'"]')];const members=rows.map(row=>Object.fromEntries(['tool','model','effort'].map(field=>[field,row.querySelector('[name="'+row.dataset.key+'-'+field+'"]').value])));const result=members[0];if(members.length>1)result.additional=members.slice(1);return result;}
function roleEditor(roles){return '<div class="role-editor">'+Object.keys(ROLE).map(r=>roleGroup(r,roles[r])).join('')+'</div>';}
function readRoles(form){return Object.fromEntries(Object.keys(ROLE).map(r=>[r,readRoleGroup(form,r)]));}
function catalogNotes(){return '<div class="catalog-status"><div class="catalog-toolbar"><span role="status">'+ (state.catalog.refreshing?'모델 목록 확인 중…':'모델 목록은 설치된 도구에서 하루 한 번 확인 · 추론 요청 없음')+'</span><button type="button" class="quiet" data-action="refresh-models"'+(state.catalog.refreshing?' disabled':'')+'>모델 목록 새로고침</button></div><details class="model-sources"><summary>마지막 확인 · 목록 안내</summary>'+Object.entries(state.catalog.tools).map(([t,v])=>'<p><b>'+TOOL[t]+'</b> · '+(v.last_checked_at?date(v.last_checked_at):'확인된 목록 없음')+'<br>'+esc(v.note)+(v.error?'<br><span class="catalog-warning">'+esc(v.error)+(v.last_checked_at?' 이전 목록을 표시합니다.':'')+'</span>':'')+'</p>').join('')+'</details>'+(Object.values(state.catalog.tools).some(v=>v.error)?'<p class="catalog-warning">일부 도구의 목록을 갱신하지 못했습니다. 목록 안내에서 확인하세요.</p>':'')+(state.catalog.storage_error?'<p class="catalog-warning">'+esc(state.catalog.storage_error)+'</p>':'')+'</div>';}
function applyCatalog(value){
 const changed=JSON.stringify(Object.values(state.catalog?.tools||{}).map(t=>t.models))!==JSON.stringify(Object.values(value.tools).map(t=>t.models));state.catalog=value;
 if(changed)$$('#defaults-form,#task-form').forEach(form=>{if(form.dataset.busy)return;const roles=readRoles(form),focused=form.contains(document.activeElement)?document.activeElement.name:null;const editor=form.querySelector('.role-editor');if(editor)editor.outerHTML=roleEditor(roles);if(focused)form.elements[focused]?.focus();});
 $$('.catalog-status').forEach(n=>{const open=n.querySelector('details')?.open;n.outerHTML=catalogNotes();if(open)$('.catalog-status details').open=true;});
 if($('#integration-tools'))$('#integration-tools').innerHTML=integrationTools();
}
function pollCatalog(){
 clearTimeout(catalogTimer);if(!state.catalog?.refreshing)return;const token=routeToken;
 catalogTimer=setTimeout(async()=>{try{const value=await api('collaboration/models');if(token!==routeToken)return;applyCatalog(value);pollCatalog();}catch(e){if(token!==routeToken)return;applyCatalog({...state.catalog,refreshing:false,storage_error:'목록 확인이 중단되었습니다. 새로고침으로 다시 확인하세요.'});}},1500);
}
function assignments(roles){return '<div class="assignments">'+Object.keys(ROLE).map(r=>'<div class="assignment role-'+r+'"><span class="role-title">'+ROLE[r]+' · '+(1+(roles[r].additional||[]).length)+'명</span>'+[roles[r],...(roles[r].additional||[])].map(a=>'<b>'+mark(a.tool)+TOOL[a.tool]+'</b><small>'+esc(modelName(a))+' · '+esc(effortName(a))+'</small>').join('')+'</div>').join('')+'</div>';}

/* ---------- project picker: existing projects only ---------- */
const pickerHandlers={
 home(id){state.homeProject=id;keep('workspace-home-project',id);state.filter='all';state.search='';loadHome(true);},
 task(id){updateDraft({board_id:id});projectChanged(id);}
};
function pickerValue(name){return name==='home'?state.homeProject:state.draft?.board_id||'';}
function pickerButton(name,all=false){const p=board(pickerValue(name));return '<div class="picker" data-picker="'+name+'"'+(all?' data-all="1"':'')+'><button type="button" class="picker-button" data-action="picker-toggle" aria-haspopup="listbox" aria-expanded="false" aria-label="프로젝트 선택"><span class="picker-label">'+(p?esc(p.name):all?'전체 프로젝트':'프로젝트를 선택하세요')+'</span><small>'+(p?esc(deviceLabel(p))+' · '+KIND[kindOf(p)]:all?pickerItems().length+'개 프로젝트':'검색해서 선택')+'</small><i aria-hidden="true">▾</i></button><div class="picker-pop" hidden></div></div>';}
function pickerItems(query=''){
 const q=query.trim().toLowerCase();
 return state.projects.filter(p=>kindOf(p)==='project'&&p.exists!==false&&(!q||(p.name+' '+p.directory).toLowerCase().includes(q)))
  .sort((a,b)=>(b.origin==='manual')-(a.origin==='manual')||(state.boards[b.id]?.all||0)-(state.boards[a.id]?.all||0)||a.name.localeCompare(b.name,'ko'));
}
function pickerList(picker){
 const name=picker.dataset.picker,pop=picker.querySelector('.picker-pop'),query=pop.querySelector('input[type=search]').value,items=pickerItems(query),value=pickerValue(name);
 pop.querySelector('.picker-list').innerHTML=(picker.dataset.all&&!query?'<button type="button" role="option" class="picker-option" data-picker-value="" aria-selected="'+(!value)+'"><b>전체 프로젝트</b><small>모든 프로젝트의 작업</small></button>':'')+items.slice(0,40).map(p=>'<button type="button" role="option" class="picker-option" data-picker-value="'+esc(p.id)+'" aria-selected="'+(p.id===value)+'"><b>'+esc(p.name)+'</b><small>'+esc(deviceLabel(p))+' · '+esc(p.directory)+'</small></button>').join('')+(items.length>40?'<p class="hint">'+(items.length-40)+'개 더 있습니다. 이름이나 경로로 검색해 좁히세요.</p>':'')+(!items.length?'<p class="hint">조건에 맞는 프로젝트가 없습니다.</p>':'');
 pop.querySelector('.picker-count').textContent='프로젝트 '+pickerItems().length+'개';
}
function closePickers(focus=false){let closed=false;$$('.picker-pop:not([hidden])').forEach(pop=>{pop.hidden=true;pop.replaceChildren();const button=pop.parentElement.querySelector('.picker-button');button.setAttribute('aria-expanded','false');if(focus)button.focus();closed=true;});return closed;}
function openPicker(picker){
 closePickers();const pop=picker.querySelector('.picker-pop');
 pop.innerHTML='<input type="search" aria-label="프로젝트 검색" placeholder="이름·경로로 검색" autocomplete="off"><div class="picker-list" role="listbox" aria-label="프로젝트 목록"></div><p class="picker-count hint"></p>';
 pop.hidden=false;picker.querySelector('.picker-button').setAttribute('aria-expanded','true');pickerList(picker);pop.querySelector('input[type=search]').focus();
}
function refreshPicker(name){const node=$('.picker[data-picker="'+name+'"]');if(node)node.outerHTML=pickerButton(name,!!node.dataset.all);}

/* ---------- home ---------- */
function taskCard(t){const b=board(t.board_id),order=Object.keys(ROLE),stage=t.flow_stage==='preparation'?'plan':['validate','browser'].includes(t.flow_stage)?'test':t.flow_stage,role=order.includes(stage)?stage:phaseOf(t)==='done'?'review':'plan',a=t.roles[role],done=phaseOf(t)==='done';
 return '<a class="task-card" href="/#'+taskHref(t)+'"><div class="task-main"><div class="task-meta-line"><span>'+esc(projectName(t.board_id))+'</span><span>'+esc(deviceLabel(b))+'</span></div><h3>'+esc(t.title)+'</h3><div class="row"><span class="tag '+taskTone(t)+'">'+esc(taskStatus(t))+'</span><time datetime="'+t.updated_at+'">'+ago(t.updated_at)+'</time></div></div><div class="task-progress"><div class="task-people">'+mark(a.tool)+'<small>'+esc(t.graph_status?'분업 팀':TOOL[a.tool])+'</small></div>'+miniTrack(t)+'<small>'+(t.graph_status?esc(GRAPH_STATUS[t.graph_status]||'분업'):done?'검수·반영 완료':t.flow_stage==='preparation'?'AI 작업 준비':t.flow_stage==='validate'?'검증 명령':t.flow_stage?ROLE[role]:'시작 전')+'</small></div><span class="open">'+taskCall(t)+'</span></a>';}
function visibleTasks(){if(!state.legacy)return state.tasks;const q=state.search.toLowerCase();return state.tasks.filter(t=>(!state.homeProject||t.board_id===state.homeProject)&&(state.filter==='all'||phaseOf(t)===state.filter)&&(!q||(t.title+' '+projectName(t.board_id)).toLowerCase().includes(q)));}
function taskCards(){const tasks=visibleTasks();if(tasks.length)return tasks.map(taskCard).join('');
 const filtered=state.filter!=='all'||state.search;return '<div class="empty"><h3>'+(filtered?'조건에 맞는 작업이 없습니다':state.homeProject?'이 프로젝트에 아직 작업이 없습니다':'첫 작업을 시작해 보세요')+'</h3><p>'+(filtered?'필터나 검색어를 바꿔 보세요.':'목표와 프로젝트를 정하면 설계부터 검수까지 한 흐름으로 진행합니다.')+'</p>'+(filtered?'':'<button type="button" class="primary" data-action="new">＋ 새 작업</button>')+'</div>';}
function statCards(){return FILTERS.map(([id,label])=>'<button type="button" class="stat'+(id==='attention'?' attention':'')+(state.filter===id?' active':'')+'" data-action="task-filter" data-filter="'+id+'" aria-pressed="'+(state.filter===id)+'" aria-controls="tasks"><span>'+label+'</span><strong'+(state.counts?'':' title="서버 업데이트 필요"')+'>'+(state.counts?state.counts[id]:'–')+'</strong></button>').join('');}
const ACTIVITY={task:{created:'작업을 만들었습니다',edited:'목표·담당을 수정했습니다',archived:'보관함으로 옮겼습니다',restored:'보관을 해제했습니다'},run:{preparing:'작업본 준비 중',running:'실행 중',stopping:'중단 중',succeeded:'AI 응답 완료',failed:'실행 실패',stopped:'실행 중단',interrupted:'서버 종료로 중단'}};
function activityText(a){return a.kind==='task'?ACTIVITY.task[a.detail]||'작업 변경':a.kind==='run'?(a.tool==='validator'?'검증 명령':ROLE[a.role]||a.role)+' · '+(ACTIVITY.run[a.detail]||a.detail):a.kind==='graph'?(GRAPH_STATUS[a.detail]||'분업 · '+a.detail):(a.remote?'원격 자동 진행 · ':'자동 진행 · ')+(STATUS[a.detail]||a.detail);}
function todoList(){if(!state.attention)return needsServer('내가 할 일');return state.attention.map(t=>'<a class="attention-item" href="/#'+taskHref(t)+'"><span class="tag attention">'+esc(taskStatus(t))+'</span><h3>'+esc(t.title)+'</h3><p>'+esc(projectName(t.board_id))+' · '+ago(t.updated_at)+'</p><span class="text-link">'+taskCall(t)+'</span></a>').join('')||'<p class="hint">지금 확인할 일이 없습니다.</p>';}
function activityList(){if(!state.activity)return needsServer('최근 활동');return state.activity.length?'<ul class="activity">'+state.activity.map(a=>'<li><a href="/#task/'+a.task_id+(a.kind==='run'?'/runs':a.kind==='graph'?'/graph':'')+'">'+esc(activityText(a))+'</a><time datetime="'+a.at+'">'+ago(a.at)+' · '+esc(a.title)+'</time></li>').join('')+'</ul>':'<p class="hint">아직 작업 기록이 없습니다.</p>';}
function home(){const current=board(state.homeProject);
 return '<section class="home-workspace">'+pageTitle('나의 작업실','','<span class="picker-caption">프로젝트</span>'+pickerButton('home',true))+
 '<div class="stat-grid" role="group" aria-label="상태별 작업">'+statCards()+'</div>'+
 '<div class="two-col"><section aria-label="작업 목록"><div class="toolbar"><h2 id="home-list-title">'+FILTERS.find(f=>f[0]===state.filter)[1]+'</h2><input class="search" id="task-search" type="search" aria-label="작업 검색" placeholder="작업·프로젝트 검색" value="'+esc(state.search)+'"></div><div id="tasks" class="task-list" aria-live="polite">'+taskCards()+'</div><button type="button" id="more" data-action="more" class="section-gap"'+(state.next===null?' hidden':'')+'>더 보기</button></section>'+
 '<aside class="right-rail"><section class="card"><h2>내가 할 일 <span class="count" id="todo-count">'+(state.attention?state.attention.length:'–')+'</span></h2><div id="todo">'+todoList()+'</div></section><section class="card"><h2>최근 활동</h2><div id="activity">'+activityList()+'</div></section></aside></div>'+
 '<div class="home-create"><div><strong>새로운 작업을 시작하세요</strong><span>'+(current?esc(current.name)+'에서 목표와 담당을 정해 시작합니다.':'프로젝트와 목표를 정해 새 작업을 시작합니다.')+'</span></div><button type="button" class="primary" data-action="new">＋ 새 작업</button></div></section>';
}
function tasksQuery(offset=0){return 'collaboration/tasks?archived=0&offset='+offset+(state.legacy?'':'&board='+encodeURIComponent(state.homeProject)+'&status='+state.filter+'&q='+encodeURIComponent(state.search));}
async function fetchHome(pages=1){
 const query=tasksQuery(),project=state.homeProject,legacy=state.legacy;
 const results=[];for(let page=0;page<pages;page++){const result=await api(query.replace('offset=0','offset='+page*50));results.push(result);if(result.next_offset===null)break;}
 const overview=legacy?null:await api('collaboration/overview?board='+encodeURIComponent(project));
 const everything=legacy||!project?overview:await api('collaboration/overview');
 return {results,overview,everything,query};
}
function applyHome({results,overview,everything,query}){
 if(query!==tasksQuery())return false;
 state.tasks=[...new Map(results.flatMap(r=>r.tasks).map(t=>[t.id,t])).values()];state.total=results[0].total;state.next=results.at(-1).next_offset;state.counts=results[0].counts||null;
 state.attention=overview?overview.attention:null;state.activity=overview?overview.activity:null;state.attentionAll=everything?everything.attention:null;if(everything)state.boards=everything.boards;return true;
}
function paintHome(){
 if(route().page!=='home'||!$('#tasks'))return;
 $('#tasks').innerHTML=taskCards();$('#more').hidden=state.next===null;$('.stat-grid').innerHTML=statCards();$('#home-list-title').textContent=FILTERS.find(f=>f[0]===state.filter)[1];
 $('#todo').innerHTML=todoList();$('#todo-count').textContent=state.attention?state.attention.length:'–';$('#activity').innerHTML=activityList();paintShell();
}
async function loadHome(full=false){const token=routeToken,request=++homeRequest;homeLoading=true;try{const data=await fetchHome();if(token!==routeToken||request!==homeRequest||!applyHome(data))return;if(full){$('#main').innerHTML=home();paintShell();}else paintHome();}catch(e){if(token===routeToken&&request===homeRequest)error(e.message);}finally{if(request===homeRequest)homeLoading=false;}}
function pollHome(token){homeTimer=setTimeout(async()=>{if(token!==routeToken)return;try{if(!homeLoading&&!document.hidden&&!$('#modal').open&&!$('.picker-pop:not([hidden])')){const request=homeRequest,data=await fetchHome(Math.max(1,Math.ceil(state.tasks.length/50)));if(token!==routeToken||request!==homeRequest)return;const before=JSON.stringify([state.tasks,state.counts,state.attention,state.activity]);if(!applyHome(data))return;if(before!==JSON.stringify([state.tasks,state.counts,state.attention,state.activity]))paintHome();$('#connection').textContent='● Main 연결됨';}}catch{if(token===routeToken)$('#connection').textContent='○ 연결 재확인 중';}finally{if(token===routeToken)pollHome(token);}},5000);}

/* ---------- projects ---------- */
function projectCounts(id){return state.boards[id]||{all:0,running:0,attention:0,done:0};}
function projectCards(){
 const q=state.projectSearch.trim().toLowerCase(),list=state.projects.filter(p=>(state.projectWorktrees||state.legacy||kindOf(p)==='project')&&(!q||(p.name+' '+p.directory).toLowerCase().includes(q)))
  .sort((a,b)=>(b.origin==='manual')-(a.origin==='manual')||projectCounts(b.id).all-projectCounts(a.id).all||a.name.localeCompare(b.name,'ko'));
 if(!list.length)return '<div class="empty"><h3>'+(state.projects.length?'검색된 프로젝트가 없습니다':'등록된 프로젝트가 없습니다')+'</h3><p>'+(state.projects.length?'검색어를 바꾸거나 작업본·임시 폴더 포함을 켜 보세요.':'개발 폴더를 등록하면 작업과 칸반 기록에 함께 연결됩니다.')+'</p></div>';
 return '<div class="grid3">'+list.slice(0,state.projectLimit).map(p=>{const c=projectCounts(p.id);return '<article class="card project-card"><div class="row between"><span class="tag kind-'+kindOf(p)+'">'+KIND[kindOf(p)]+'</span><span class="tag">'+esc(deviceLabel(p))+'</span></div><h2><a href="/#project/'+esc(p.id)+'">'+esc(p.name)+'</a></h2><p class="path">'+esc(p.directory)+'</p>'+(p.exists===false?'<p class="catalog-warning">이 컴퓨터에서 폴더를 찾을 수 없습니다.</p>':'')+(kindOf(p)==='worktree'&&p.group?'<p class="hint">'+(p.parent_inferred?'원본 추정: ':'원본 프로젝트: ')+(p.parent_id?'<a href="/#project/'+esc(p.parent_id)+'">'+esc(p.group)+'</a>':esc(p.group))+'</p>':'')+'<div class="stats-inline"><div><b>'+c.all+'</b><span>작업</span></div><div><b>'+c.running+'</b><span>실행 중</span></div><div><b>'+c.attention+'</b><span>확인 필요</span></div></div><div class="actions"><a class="text-link" href="/#project/'+esc(p.id)+'">프로젝트 열기 →</a><button type="button" class="quiet small" data-action="project-task" data-project="'+esc(p.id)+'">새 작업</button></div></article>';}).join('')+'</div>'+(list.length>state.projectLimit?'<button type="button" class="section-gap" data-action="project-more">'+(list.length-state.projectLimit)+'개 더 보기</button>':'');
}
function projectsPage(){const hidden=state.projects.filter(p=>kindOf(p)!=='project').length;
 return pageTitle('프로젝트',state.legacy?'전체 '+state.projects.length+'개':'프로젝트 '+(state.projects.length-hidden)+'개 · 수집된 작업본·임시 폴더 '+hidden+'개','<button type="button" class="primary" data-action="project-register">＋ 프로젝트 등록</button>')+
 '<div class="toolbar"><input class="search" id="project-search" type="search" placeholder="프로젝트 이름·경로 검색" aria-label="프로젝트 검색" value="'+esc(state.projectSearch)+'"><label class="check"><input type="checkbox" id="project-worktrees"'+(state.projectWorktrees||state.legacy?' checked':'')+(state.legacy?' disabled':'')+'> 작업본·임시 폴더 포함</label></div>'+
 (state.legacy?needsServer('프로젝트와 작업본의 구분'):'<p class="hint">세션 기록에서 자동 수집된 작업본(worktree) 폴더는 삭제하거나 합치지 않고 따로 분류해 둡니다. 기록은 칸반 기록에서 그대로 볼 수 있습니다.</p>')+'<div id="project-list" class="section-gap">'+projectCards()+'</div>';
}
function pmIndexPage(){
 const list=state.projects.filter(p=>kindOf(p)==='project'&&p.exists!==false).sort((a,b)=>projectCounts(b.id).all-projectCounts(a.id).all||(b.origin==='manual')-(a.origin==='manual')||a.name.localeCompare(b.name,'ko'));
 return pageTitle('PM·리서치','아이디어·시장조사를 하고, 에픽·우선순위·선행 작업으로 프로젝트 전체를 관리합니다.')+'<p class="hint">코드를 만드는 일은 「＋ 새 작업」, 조사와 계획은 여기서 합니다. 프로젝트를 고르면 그 프로젝트의 PM 보드가 열립니다.</p>'+
  (list.length?'<div class="grid3 section-gap">'+list.map(p=>{const c=projectCounts(p.id);return '<article class="card project-card"><div class="row between"><span class="tag">'+esc(deviceLabel(p))+'</span><span class="tag">작업 '+c.all+'</span></div><h2><a href="/#project/'+esc(p.id)+'/pm">'+esc(p.name)+'</a></h2><p class="path">'+esc(p.directory)+'</p><div class="actions"><a class="text-link" href="/#project/'+esc(p.id)+'/pm">PM 보드 열기 →</a></div></article>';}).join('')+'</div>':'<div class="empty section-gap"><h3>등록된 프로젝트가 없습니다</h3><p>프로젝트를 등록하면 PM 보드를 쓸 수 있습니다.</p><a class="text-link" href="/#projects">프로젝트로 이동 →</a></div>');
}
function projectPage(r){const p=board(r.id);if(!p)return '<div class="empty"><h2>프로젝트를 찾을 수 없습니다</h2><p><a href="/#projects">프로젝트 목록으로</a></p></div>';
 const c=projectCounts(p.id),children=state.projects.filter(x=>x.parent_id===p.id);
 const info='<section class="card"><h2>프로젝트 정보</h2><dl class="task-meta"><dt>구분</dt><dd>'+KIND[kindOf(p)]+(p.origin==='manual'?' · 직접 등록':' · 세션 기록에서 수집')+'</dd><dt>컴퓨터</dt><dd>'+esc(deviceLabel(p))+'</dd><dt>폴더</dt><dd>'+esc(p.directory)+(p.exists===false?' · 찾을 수 없음':'')+'</dd><dt>등록</dt><dd>'+date(p.created_at)+'</dd></dl><div class="actions"><a class="text-link" href="/kanban">칸반 기록에서 세션 보기 ↗</a></div></section>'+(children.length?'<section class="card section-gap"><h2>연결된 작업본 <span class="count">'+children.length+'</span></h2><p class="hint">이 프로젝트에서 갈라진 작업본 폴더입니다. 세션 기록은 그대로 보존됩니다.</p><ul class="activity">'+children.slice(0,8).map(x=>'<li><a href="/#project/'+esc(x.id)+'">'+esc(x.name)+(x.parent_inferred?' · 원본 추정':'')+'</a><time>'+esc(x.directory)+'</time></li>').join('')+'</ul>'+(children.length>8?'<p class="hint">외 '+(children.length-8)+'개 · 프로젝트 목록에서 작업본 포함을 켜 확인하세요.</p>':'')+'</section>':'');
 const body=r.tab==='pm'?'<div id="pm-panel"><p class="loading">PM 보드를 불러오고 있습니다…</p></div>'
  :r.tab==='tasks'?'<div class="two-col"><section><div class="toolbar"><h2>이 프로젝트의 작업</h2><a class="text-link" href="/#archive">보관함 →</a></div><div id="project-tasks" class="task-list"><p class="loading">작업을 불러오고 있습니다…</p></div></section><aside class="right-rail">'+info+'</aside></div>'
  :r.tab==='method'?'<div class="two-col"><section class="card" id="policy-panel"></section><aside class="right-rail"><section class="card"><h2>작업 방식</h2><ul class="plain-list"><li>모든 변경은 별도 작업본에서 진행합니다.</li><li>계획은 내가 승인한 뒤에만 구현합니다.</li><li>프로그램 검증은 네트워크를 차단하고 실행합니다.</li><li>원본 반영은 변경을 확인한 뒤 직접 실행합니다. Git 커밋·푸시는 하지 않습니다.</li></ul><p class="hint">이 네 가지는 규칙 본문과 무관하게 항상 적용됩니다.</p></section></aside></div>'
  :'<div class="two-col"><section class="card" id="verify-panel"><p class="loading">검증 기준을 불러오고 있습니다…</p></section><aside class="right-rail">'+info+'</aside></div>';
 return '<a class="back" href="/#projects">← 프로젝트</a>'+pageTitle(p.name,p.directory,'<button type="button" class="primary" data-action="project-task" data-project="'+esc(p.id)+'">＋ 새 작업</button>')+'<div class="stat-grid static"><div class="stat"><span>작업'+(c.archived_done?' · 보관한 완료 '+c.archived_done+'개 포함':'')+'</span><strong>'+(c.all+(c.archived_done||0))+'</strong></div><div class="stat"><span>실행 중</span><strong>'+c.running+'</strong></div><div class="stat attention"><span>내 확인 필요</span><strong>'+c.attention+'</strong></div><div class="stat"><span>완료</span><strong>'+(c.done+(c.archived_done||0))+'</strong></div></div>'+tabs('프로젝트 화면',PROJECT_TABS,r.tab,t=>'project/'+p.id+'/'+t)+body;
}
async function mountProject(r,token){const p=board(r.id);if(!p)return;
 if(r.tab==='tasks')await loadProjectTasks(p,token);
 if(r.tab==='pm'){if(typeof WorkspacePM==='undefined')$('#pm-panel').innerHTML=needsServer('PM 보드');else await WorkspacePM.mount({api,esc,board:p,toast,defaults:state.defaults,catalog:state.mainCatalog||state.catalog});}
 if(r.tab==='method')await WorkspacePolicies.mount({api,esc,projects:state.projects,board:p.id});
 if(r.tab==='verify'){const host=$('#verify-panel');if(state.legacy){host.innerHTML='<h2>검증 기준</h2>'+needsServer('프로젝트 검증 기준');return;}
  const settings=await api('collaboration/project-settings?board='+encodeURIComponent(p.id));if(token!==routeToken)return;const value=settings.validation||PRESETS.python,preset=Object.keys(PRESETS).find(k=>JSON.stringify(PRESETS[k])===JSON.stringify(value))||'custom';
  host.innerHTML='<h2>검증 기준</h2><p class="hint">이 프로젝트의 새 작업에 기본으로 채울 검증 명령입니다. 작업을 시작할 때 바꿀 수 있고, 이미 시작한 작업은 시작 당시의 명령을 유지합니다.</p><form id="verify-form" data-board="'+esc(p.id)+'"><div class="execution-controls"><label>검증 방법<select name="preset" aria-label="검증 방법">'+Object.entries(PRESET_NAMES).map(([k,v])=>'<option value="'+k+'"'+(k===preset?' selected':'')+'>'+v+'</option>').join('')+'</select></label></div>'+validationEditor(JSON.stringify(value),preset==='custom')+'<p class="hint">'+(settings.validation?'저장된 프로젝트 기준입니다.':'저장된 기준이 없어 기본값(Python unittest)을 표시합니다.')+' 검증 명령은 별도 작업본에서 네트워크 접근 없이 실행됩니다.</p>'+(settings.browser_available===undefined?'':WorkspaceAutomation.browserOption(settings.browser,esc)+(settings.browser_available?'':'<p class="hint">이 컴퓨터에서 Google Chrome을 찾지 못했습니다. 설치한 뒤 사용할 수 있습니다.</p>'))+'<p class="form-error" role="alert"></p><div class="actions"><button type="button" class="quiet" data-action="verify-clear"'+(settings.validation||settings.browser?'':' disabled')+'>저장한 기준 지우기</button><button type="submit" class="primary">검증 기준 저장</button></div></form>';WorkspaceAutomation.bindBrowser(host);}
}
async function loadProjectTasks(p,token,offset=0){
 const data=await api('collaboration/tasks?archived=0&offset='+offset+(state.legacy?'':'&board='+encodeURIComponent(p.id)));if(token!==routeToken)return;
 const list=state.legacy?data.tasks.filter(t=>t.board_id===p.id):data.tasks,host=$('#project-tasks');if(!host)return;
 host.querySelector('[data-action=project-tasks-more]')?.remove();
 if(!offset)host.replaceChildren();host.insertAdjacentHTML('beforeend',list.map(taskCard).join(''));
 if(data.next_offset!==null&&data.next_offset!==undefined)host.insertAdjacentHTML('beforeend','<button type="button" class="section-gap" data-action="project-tasks-more" data-offset="'+data.next_offset+'">작업 더 보기</button>');
 if(!host.children.length)host.innerHTML='<div class="empty"><h3>아직 작업이 없습니다</h3><p>이 프로젝트에서 첫 작업을 시작하세요.</p><button type="button" class="primary" data-action="project-task" data-project="'+esc(p.id)+'">＋ 새 작업</button></div>';
}

/* ---------- task detail ---------- */
function taskTabs(local){return local?TASK_TABS:TASK_TABS.filter(t=>!['graph','terminal'].includes(t[0]));}
function taskPage(tab){const t=state.task,p=board(t.board_id),local=!p?.device_id;const events={created:'작업 생성',edited:'목표·담당 수정',archived:'보관함으로 이동',restored:'보관 해제'};
 const pane=(id,html)=>'<div class="tab-pane" data-pane="'+id+'" role="region" aria-label="'+TASK_TABS.find(x=>x[0]===id)[1]+'" tabindex="-1"'+(id===tab?'':' hidden')+'>'+html+'</div>';
 return '<a class="back" href="/#home">← 작업</a>'+pageTitle(t.title,projectName(t.board_id)+' · '+deviceLabel(p),'<span class="tag '+taskTone(t)+'" id="task-status">'+esc(taskStatus(t))+'</span>'+(!t.archived?'<button type="button" class="quiet small" data-action="edit">목표·담당 수정</button>':'')+'<button type="button" class="quiet small" data-action="archive-task">'+(t.archived?'보관 해제':'보관')+'</button>')+
 tabs('작업 화면',taskTabs(local),tab,x=>'task/'+t.id+(x==='progress'?'':'/'+x))+(state.startError?'<div class="notice" role="alert"><b>작업은 저장했지만 시작하지 못했습니다.</b> '+esc(state.startError)+' 아래에서 조건을 확인한 뒤 다시 시작하세요.</div>':'')+
 pane('progress','<section id="workspace-stage" aria-label="작업 진행 단계"></section><div class="task-layout"><div><section id="automation-panel" class="card" aria-label="자동 진행"></section><details class="card section-gap task-details"><summary>목표와 저장한 담당 보기</summary><div class="task-goal">'+esc(t.goal)+'</div>'+assignments(t.roles)+'</details></div><aside><section class="card"><h2>작업 정보</h2><dl class="task-meta"><dt>프로젝트</dt><dd>'+(p?'<a href="/#project/'+esc(p.id)+'">'+esc(p.name)+'</a>':'프로젝트 정보 확인 필요')+'</dd><dt>실행 위치</dt><dd>'+esc(deviceLabel(p))+'</dd><dt>프로젝트 폴더</dt><dd>'+esc(p?.directory||'확인 필요')+'</dd><dt>만든 시각</dt><dd>'+date(t.created_at)+'</dd><dt>마지막 저장</dt><dd>'+date(t.updated_at)+'</dd></dl></section><section class="card section-gap"><h2>변경 이력</h2>'+t.events.map(e=>'<div class="event">'+(events[e.kind]||'변경')+'<time datetime="'+e.created_at+'">'+date(e.created_at)+'</time></div>').join('')+'</section></aside></div>')+
 pane('chat','<section id="execution-panel" class="card" aria-label="대화와 직접 실행"></section>')+
 pane('review','<section id="review-panel" class="card" aria-label="변경과 검증"></section>')+
 pane('runs','<section id="runs-panel" class="card" aria-label="실행 기록"></section><section id="history-panel" class="card section-gap" aria-label="자동 진행 기록"></section>')+
 (local?pane('graph','<section class="card" id="graph-panel"></section>'):'')+
 pane('tools',(local?'<section class="card" id="routing-panel"></section>':'')+'<section class="card'+(local?' section-gap':'')+'" id="policy-panel"></section>')+
 (local?pane('terminal','<section class="card" id="terminal-panel"></section>'):'');
}
function showTaskTab(tab,focus=false){const local=!board(state.task.board_id)?.device_id;if(!taskTabs(local).some(t=>t[0]===tab))tab='progress';
 $$('[data-pane]').forEach(p=>p.hidden=p.dataset.pane!==tab);$$('.tabs [data-tab]').forEach(a=>{const on=a.dataset.tab===tab;a.classList.toggle('active',on);if(on)a.setAttribute('aria-current','page');else a.removeAttribute('aria-current');});
 paintShell();window.dispatchEvent(new Event('resize'));if(focus)$('[data-pane="'+tab+'"]')?.focus({preventScroll:true});
}
document.addEventListener('workspace-tab',e=>{if(state.mounted&&route().page==='task')navigate('task/'+state.mounted+(e.detail==='progress'?'':'/'+e.detail));});
document.addEventListener('workspace-panel',e=>document.dispatchEvent(new CustomEvent('workspace-tab',{detail:e.detail==='execution-panel'?'chat':'progress'})));

/* ---------- toolbox / terminal / archive / settings ---------- */
function toolboxPage(tab){const intro={active:'등록한 도구와 상태, 지금 필요한 행동을 먼저 봅니다. 버전·권한 같은 기술 항목은 고급 설정에 있습니다.',recommended:'정해 둔 출처에서 새 후보를 정기적으로 찾습니다. 후보는 검증된 도구가 아니며 자동으로 설치하지 않습니다.',trials:'같은 과제로 기준 버전과 후보 버전을 격리해 시험하고, 실행 근거로 비교합니다.',updates:'비교 시험을 통과한 버전만 새 작업에 적용하고, 이전 고정 버전으로 복구할 수 있습니다.'}[tab];
 return pageTitle('도구함',intro)+tabs('도구함 보기',TOOLBOX_TABS,tab,t=>'toolbox/'+t)+'<section class="card" id="'+({active:'tools-panel',recommended:'discovery-panel',trials:'evaluations-panel',updates:'evaluations-panel'})[tab]+'" data-view="'+tab+'"></section>';}
function terminalPage(r){const list=state.terminalTasks||[],selected=list.find(t=>t.id===r.id);
 return pageTitle('터미널','작업별 작업본에서 셸을 직접 엽니다. 입력 권한을 가진 탭만 명령을 보낼 수 있습니다.')+(list.length?'<div class="terminal-layout"><aside class="card terminal-list" aria-label="작업 선택">'+list.map(t=>{const remote=!!board(t.board_id)?.device_id;return '<a href="/#terminal/'+t.id+'" class="'+(t.id===r.id?'active':'')+(remote?' disabled':'')+'"'+(t.id===r.id?' aria-current="true"':'')+'><b>'+esc(t.title)+'</b><small>'+esc(projectName(t.board_id))+' · '+esc(deviceLabel(board(t.board_id)))+(remote?' · 원격 작업은 수동 터미널 미지원':'')+'</small></a>';}).join('')+'</aside><div>'+(selected?(board(selected.board_id)?.device_id?'<section class="card"><h2>원격 작업</h2><p class="unsupported">원격 컴퓨터의 작업은 이 화면에서 수동 터미널을 열 수 없습니다. 실행 출력은 작업의 실행 이력에서 확인하세요.</p></section>':'<section class="card" id="terminal-panel"></section><p class="hint section-gap"><a class="text-link" href="/#task/'+selected.id+'">이 터미널의 작업 열기 →</a></p>'):'<section class="card"><h2>작업을 선택하세요</h2><p class="hint">왼쪽에서 작업을 고르면 그 작업의 최근 작업본에서 터미널을 열 수 있습니다. 터미널이 열려 있는 동안 그 작업의 AI 실행은 대기합니다.</p></section>')+'</div></div>':'<div class="empty"><h3>터미널을 열 작업이 없습니다</h3><p>작업을 만들면 그 작업의 작업본에서 터미널을 열 수 있습니다.</p><button type="button" class="primary" data-action="new">＋ 새 작업</button></div>');}
function archiveCards(){const q=state.archiveSearch.trim().toLowerCase(),list=state.archive.filter(t=>!q||(t.title+' '+projectName(t.board_id)).toLowerCase().includes(q));return list.map(t=>'<article class="archive-item"><div><h3><a href="/#task/'+t.id+'/runs">'+esc(t.title)+'</a></h3><p>'+esc(projectName(t.board_id))+' · '+esc(deviceLabel(board(t.board_id)))+' · 마지막 변경 '+ago(t.updated_at)+' · '+esc(STATUS[t.flow_status]||STATUS[t.run_status]||'실행 기록 없음')+'</p></div><div class="actions"><a class="text-link" href="/#task/'+t.id+'/runs">기록 보기</a><button type="button" class="quiet" data-action="restore" data-task="'+t.id+'" data-revision="'+t.revision+'">복원</button></div></article>').join('')||'<div class="empty"><h3>'+(state.archive.length?'검색된 작업이 없습니다':'보관한 작업이 없습니다')+'</h3><p>'+(state.archive.length?'검색어를 바꿔 보세요.':'작업 화면의 보관 버튼으로 끝난 작업을 여기로 옮길 수 있습니다.')+'</p></div>';}
function archivePage(){return pageTitle('보관함',state.archiveTotal+'개 작업')+'<div class="toolbar"><input class="search" id="archive-search" type="search" placeholder="보관한 작업 검색" aria-label="보관함 검색" value="'+esc(state.archiveSearch)+'"><a class="text-link" href="/#home">작업 목록 →</a></div><div id="archive-list">'+archiveCards()+'</div>'+(state.archiveNext!==null?'<button type="button" class="section-gap" data-action="archive-more">더 보기</button>':'');}
function integrationTools(){return Object.entries(state.mainCatalog.tools).map(([id,v])=>{const usable=v.models.filter(m=>m.value).length;return '<div class="setting-row"><div class="row">'+mark(id)+'<div><h3>'+TOOL[id]+'</h3><p>'+(v.error?'<span class="catalog-warning">'+esc(v.error)+'</span>':usable?'선택 가능한 모델 '+usable+'개':'확인된 모델 없음')+'</p><small>'+esc(v.models.filter(m=>m.value).map(m=>m.label).join(' · ')||v.note)+'</small></div></div><div><span class="tag '+(v.error?'attention':usable?'done':'')+'">'+(v.error?'확인 필요':usable?'목록 확인됨':'모델 없음')+'</span><small class="stamp">'+(v.last_checked_at?date(v.last_checked_at):'확인 기록 없음')+'</small></div></div>';}).join('');}
function settingsPage(tab){const head=pageTitle('설정','나의 작업실')+tabs('설정 분류',SETTINGS_TABS,tab,t=>'settings/'+t);
 if(tab==='team')return head+'<section class="card"><div class="row between"><div><h2>새 작업의 기본 팀</h2><p class="hint">도구·모델·추론 노력을 각각 고릅니다. 기본 노력은 보통이며, 이미 만든 작업의 담당은 바뀌지 않습니다.</p></div><span class="tag">Main에 저장</span></div><form id="defaults-form" data-revision="'+state.defaults.revision+'">'+roleEditor(state.defaults.roles)+catalogNotes()+'<p class="form-error" role="alert"></p><div class="actions"><span class="muted">저장만으로 AI가 실행되지는 않습니다.</span><button type="button" class="quiet" data-action="reload">입력 취소 · 최신값</button><button class="primary" type="submit">기본 팀 저장</button></div></form></section>';
 if(tab==='computers')return head+'<section id="execution-settings" class="card"><p class="loading">실행 설정을 불러오고 있습니다…</p></section><section class="card section-gap"><h2>기록 연결</h2><p class="hint">원격 컴퓨터를 새로 연결하거나 끊는 일, 수집 일시정지는 칸반 기록의 원격 컴퓨터 설정에서 합니다. 이 화면은 AI 실행 권한과 동시 실행 수만 다룹니다.</p><div id="remote-records"></div><div class="actions"><a class="text-link" href="/kanban">칸반 기록에서 원격 컴퓨터 관리 ↗</a></div></section>';
 if(tab==='integrations')return head+'<section class="card"><div class="row between"><h2>AI 도구</h2><button type="button" class="quiet small" data-action="refresh-models">모델 목록 새로고침</button></div><div id="integration-tools">'+integrationTools()+'</div><p class="hint">설치된 CLI와 로컬 서버가 알려준 목록입니다. 목록 조회는 모델 추론을 호출하지 않습니다. 로그인·계정 연결은 각 도구에서 직접 합니다.</p></section><section class="card section-gap" id="notification-settings"><h2>macOS 알림</h2><p class="loading">알림 상태를 불러오고 있습니다…</p></section><section class="card section-gap" id="integration-records"><p class="loading">수집·Obsidian 상태를 불러오고 있습니다…</p></section>';
 return head+'<section class="card" id="storage-panel"><p class="loading">작업본 용량을 계산하고 있습니다…</p></section>';
}
function drawNotifications(n){
 $('#notification-settings').innerHTML='<h2>macOS 알림</h2>'+(!n?.available?'<p class="unsupported">이 서버에서는 알림을 사용할 수 없습니다.</p>':'<div class="setting-row"><div><h3>확인할 일이 생기면 알림 받기</h3><p>'+(n.enabled?'켜짐':'꺼짐')+' · 계획 확인, AI 질문, 직접 확인, 변경 확인, 멈춤·실패, 리서치 완료, 1분 넘게 걸린 직접 지시의 답변</p><small>작업실 창을 닫아도 서버가 실행 중이면 알립니다. 알림에는 프로젝트와 작업 이름이 표시됩니다.</small></div><div class="actions">'+(n.enabled?'<button type="button" class="quiet small" data-action="notification-test">시험 알림</button>':'')+'<button type="button" class="'+(n.enabled?'quiet':'primary')+' small" data-action="notification-toggle" data-enabled="'+(!n.enabled)+'">'+(n.enabled?'알림 끄기':'알림 켜기')+'</button></div></div>'+(n.enabled?'<p class="hint">알림이 보이지 않으면 macOS의 시스템 설정 → 알림 → 나의 작업실에서 허용했는지 확인하세요. 집중 모드에서는 표시되지 않을 수 있습니다.</p>':'<p class="hint">켜면 시험 알림을 보냅니다. macOS가 허용 여부를 물으면 허용을 누르세요.</p>')+(n.error?'<p class="form-error">최근 알림을 보내지 못했습니다: '+esc(n.error)+'</p>':''));
}
async function mountSettings(tab,token){
 if(tab==='computers'){WorkspaceAutomation.settings({api,esc});try{const data=await api('remotes');if(token!==routeToken)return;$('#remote-records').innerHTML=!data.available?'<p class="unsupported">이 서버에서는 원격 기록 연결을 사용할 수 없습니다.</p>':data.devices.length?data.devices.map(d=>'<div class="setting-row"><div><h3>Remote / '+esc(d.alias||d.name||d.machine||d.id)+'</h3><p>'+esc(d.status||'상태 미확인')+'</p></div><span class="tag">'+(d.paused?'수집 일시정지':'기록 연결됨')+'</span></div>').join(''):'<p class="hint">연결된 원격 컴퓨터가 없습니다.</p>';}catch(e){if(token===routeToken)$('#remote-records').innerHTML='<p class="form-error">'+esc(e.message)+'</p>';}}
 if(tab==='integrations'){const host=$('#integration-records');if(state.legacy){$('#notification-settings').innerHTML='<h2>macOS 알림</h2>'+needsServer('알림 설정');host.innerHTML='<h2>기록 수집과 Obsidian</h2>'+needsServer('수집·Obsidian 상태')+'<div class="actions"><a class="text-link" href="/kanban">칸반 기록에서 확인 ↗</a></div>';return;}
  const data=await api('collaboration/integrations');if(token!==routeToken)return;const c=data.collection,o=data.obsidian;drawNotifications(data.notifications);
  host.innerHTML='<h2>기록 수집과 Obsidian</h2><div class="setting-row"><div><h3>Claude·Codex 기록 자동 수집</h3><p>'+(c.available===false?'이 서버는 수집기 없이 실행 중입니다.':(c.enabled?'켜짐':'꺼짐')+' · 마지막 확인 '+(c.last_scan?date(c.last_scan):'기록 없음')+' · 파일 '+(c.files??0)+'개'+(c.errors?' · 오류 '+c.errors+'건':''))+'</p></div>'+(c.available===false?'<span class="tag">사용 불가</span>':'<button type="button" class="quiet small" data-action="collection-toggle" data-enabled="'+(!c.enabled)+'">'+(c.enabled?'수집 끄기':'수집 켜기')+'</button>')+'</div><div class="setting-row"><div><h3>Obsidian 저장</h3><p>'+(!o.available?'이 서버에서는 Obsidian 연동을 사용할 수 없습니다.':'연결된 프로젝트 '+o.connected+'개 · 노트 '+o.notes+'개'+(o.conflicts?.length?' · 충돌 '+o.conflicts.length+'건':'')+(o.error?' · '+esc(o.error):''))+'</p><small>'+(o.available&&o.default_vault?'기본 보관함 '+esc(o.default_vault):'')+'</small></div><span class="tag '+(o.error||o.conflicts?.length?'attention':'')+'">'+(!o.available?'사용 불가':o.connected?'사용 중':'연결 안 됨')+'</span></div><p class="hint">Obsidian 보관함과 저장 방식은 프로젝트마다 다르게 정할 수 있어 칸반 기록의 프로젝트 설정에서 바꿉니다. 검색과 세션 원문도 칸반 기록에 있습니다.</p><div class="actions"><a class="text-link" href="/kanban">칸반 기록 열기 ↗</a></div>';}
 if(tab==='storage'){const host=$('#storage-panel');if(state.legacy){host.innerHTML='<h2>저장 공간</h2>'+needsServer('작업본 용량');return;}
  const data=await api('collaboration/storage');if(token!==routeToken)return;const labels={running:'실행 중',unapplied:'미반영 변경',applied:'반영 완료',closed:'종료됨',unlinked:'연결된 기록 없음'};
  host.innerHTML='<div class="row between"><div><small>작업실 사용 공간</small><p class="big-number">'+bytes(data.workspace_bytes+data.database_bytes)+(data.complete?'':' 이상')+'</p></div><span class="tag">작업본 '+data.workspaces.length+'개</span></div><dl class="task-meta inline"><dt>작업본</dt><dd>'+bytes(data.workspace_bytes)+(data.complete?'':' 이상 · 시간 안에 다 계산하지 못했습니다')+'</dd><dt>기록 데이터베이스</dt><dd>'+bytes(data.database_bytes)+'</dd><dt>위치</dt><dd>'+esc(data.directory)+'</dd></dl><h3 class="section-gap">작업본</h3>'+(data.workspaces.length?'<div class="table-wrap"><table class="data-table"><thead><tr><th>작업</th><th>프로젝트</th><th>상태</th><th>크기</th></tr></thead><tbody>'+data.workspaces.map(w=>'<tr><td>'+(w.task_id?'<a href="/#task/'+w.task_id+'/runs">'+esc(w.title)+'</a>':esc(w.name))+'</td><td>'+esc(w.board_id?projectName(w.board_id):'—')+'</td><td><span class="tag '+(w.protected?'attention':'done')+'">'+labels[w.state]+'</span>'+(w.protected?' <small>보호됨</small>':'')+'</td><td>'+bytes(w.bytes)+(w.complete?'':'+')+'</td></tr>').join('')+'</tbody></table></div>':'<p class="hint">아직 만들어진 작업본이 없습니다.</p>')+'<p class="unsupported">작업본 정리(삭제)는 아직 지원하지 않습니다. 이 화면은 용량과 보호 상태만 보여 주며 어떤 파일도 지우지 않습니다. 실행 중이거나 원본에 반영하지 않은 작업본은 정리 기능이 생겨도 보호 대상입니다.</p>';}
}

/* ---------- shell ---------- */
function paintShell(){
 const r=route(),group=r.page==='task'?'home':r.page==='project'?(r.tab==='pm'?'pm':'projects'):r.page;
 $$('#nav [data-route]').forEach(n=>{const active=n.dataset.route===group;n.classList.toggle('active',active);if(active)n.setAttribute('aria-current','page');else n.removeAttribute('aria-current');});
 const t=state.task,trail={home:[['작업']],projects:[['프로젝트']],pm:[['PM·리서치']],project:[['프로젝트','projects'],[board(r.id)?.name||'프로젝트'],[PROJECT_TABS.find(x=>x[0]===r.tab)?.[1]]],task:[['작업','home'],[t?.title||'작업'],[TASK_TABS.find(x=>x[0]===r.tab)?.[1]]],toolbox:[['도구함','toolbox'],[TOOLBOX_TABS.find(x=>x[0]===r.tab)?.[1]]],terminal:[['터미널']],news:[['데일리뉴스','news'],[{dev:'개발/PO·PM',design:'디자인',marketing:'마케터'}[r.tab]]],archive:[['보관함']],settings:[['설정','settings'],[SETTINGS_TABS.find(x=>x[0]===r.tab)?.[1]]]}[r.page];
 $('#breadcrumb').innerHTML='<a href="/#home">작업실</a>'+trail.map(([name,href],i)=>'<i>/</i>'+(href&&i<trail.length-1?'<a href="/#'+href+'">'+esc(name)+'</a>':'<b>'+esc(name)+'</b>')).join('');
 document.title=(r.page==='home'?'':r.page==='task'?t.title+' · '+trail.at(-1)[0]+' · ':r.page==='project'?trail[1][0]+' · ':trail.map(x=>x[0]).join(' · ')+' · ')+'나의 작업실';
 const count=state.attentionAll?state.attentionAll.length:null;$('#attention-count').textContent=count===null?'–':count;$('#attention-button').classList.toggle('has',!!count);$('#attention-button').setAttribute('aria-label',count===null?'확인이 필요한 작업 · 서버 업데이트 필요':'확인이 필요한 작업 '+count+'건');
 $('#nav-attention').hidden=!count;$('#nav-attention').textContent=count||'';
 const recent=state.projects.filter(p=>p.origin!=='internal'&&(state.boards[p.id]?.all||p.origin==='manual')).sort((a,b)=>(state.boards[b.id]?.all||0)-(state.boards[a.id]?.all||0)).slice(0,4);
 $('#side-projects').innerHTML=recent.length?'<div class="nav-caption">작업 중인 프로젝트</div>'+recent.map(p=>'<a href="/#project/'+esc(p.id)+'"><i class="project-dot"></i><span>'+esc(p.name)+'</span></a>').join(''):'';
 $('#server-notice').hidden=!state.legacy;if(state.legacy)$('#server-notice').textContent='서버 업데이트 필요 · 실행 중인 서버가 이전 버전입니다. 작업 목록·실행·규칙 등 기존 기능은 그대로 쓸 수 있지만 상태 집계, 프로젝트·작업본 구분, 내가 할 일, 최근 활동, 검증 기준, 저장 공간은 서버를 다시 시작해야 표시됩니다.';
}
function render(r){
 $('#main').innerHTML=r.page==='task'?taskPage(r.tab):r.page==='projects'?projectsPage():r.page==='pm'?pmIndexPage():r.page==='project'?projectPage(r):r.page==='toolbox'?toolboxPage(r.tab):r.page==='terminal'?terminalPage(r):r.page==='archive'?archivePage():r.page==='news'?'<div id="news-panel"><p class="loading">데일리뉴스를 불러오고 있습니다…</p></div>':r.page==='settings'?settingsPage(r.tab):home();
 document.body.dataset.page=r.page;paintShell();
}
async function load(){
 WorkspaceStage.reset();WorkspaceExecution.reset();WorkspaceAutomation.reset();clearTimeout(catalogTimer);clearTimeout(homeTimer);const token=++routeToken,r=route();error();state.mounted=null;$('#connection').textContent='연결 확인 중';
 try{
  const [defaults,projects,catalog,remotes]=await Promise.all([api('collaboration/defaults'),api('collaboration/projects'),api('collaboration/models'),api('execution/remotes')]);if(token!==routeToken)return;
  state.defaults=defaults;state.projects=projects.projects;state.legacy=projects.api===undefined;state.catalog=state.mainCatalog=catalog;state.devices=remotes.devices;
  if(r.page==='home'){applyHome(await fetchHome());}
  else{if(!state.legacy){const everything=await api('collaboration/overview');state.attentionAll=everything.attention;state.boards=everything.boards;}else state.attentionAll=null;}
  if(token!==routeToken)return;
  if(r.page==='task'){state.task=await api('collaboration/tasks/'+r.id);if(token!==routeToken)return;const b=board(state.task.board_id);if(b?.device_id){try{state.catalog=await api('execution/models?device='+b.device_id);}catch(e){error('원격 모델 목록: '+e.message);}if(token!==routeToken)return;}}
  if(r.page==='archive'){const data=await api('collaboration/tasks?archived=1');if(token!==routeToken)return;state.archive=data.tasks;state.archiveTotal=data.total;state.archiveNext=data.next_offset;}
  if(r.page==='terminal'){const data=await api('collaboration/tasks?archived=0');if(token!==routeToken)return;state.terminalTasks=data.tasks;}
  render(r);if(r.page!=='task'||!board(state.task.board_id)?.device_id)pollCatalog();
  if(r.page==='task'){const t=state.task,b=board(t.board_id),local=!b?.device_id,place=deviceLabel(b);state.mounted=t.id;state.startError=null;
   WorkspaceStage.mount({task:t,esc,mark,toolName:TOOL,modelName,effortName,locationLabel:place});
   WorkspaceExecution.mount({api,task:t,esc,mark,toolName:{...TOOL,validator:'검증 명령'},modelName,effortName,catalog:state.catalog,locationLabel:place});
   WorkspaceAutomation.mount({api,local,task:t,esc,roleRow,readRoles,roleGroup,readRoleGroup,legacy:state.legacy});
   await WorkspacePolicies.mount({api,esc,projects:state.projects,task:t});
   if(local&&token===routeToken){await WorkspaceRouting.mount({api,esc,task:t});await WorkspaceTerminal.mount({api,esc,task:t});await WorkspaceGraph.mount({api,esc,task:t,projects:state.projects});}}
  if(r.page==='toolbox'){if(r.tab==='active')await WorkspaceTools.mount({api,esc,catalog:state.mainCatalog,toolName:TOOL});else if(r.tab==='recommended')await WorkspaceDiscovery.mount({api,esc});else await WorkspaceEvaluations.mount({api,esc,view:r.tab});}
  if(r.page==='project')await mountProject(r,token);
  if(r.page==='terminal'&&$('#terminal-panel'))await WorkspaceTerminal.mount({api,esc,task:state.terminalTasks.find(t=>t.id===r.id)});
  if(r.page==='settings')await mountSettings(r.tab,token);
  if(r.page==='news'){if(typeof WorkspaceNews==='undefined')$('#news-panel').innerHTML=needsServer('데일리뉴스');else await WorkspaceNews.mount({api,esc,tab:r.tab,date:r.date,host:$('#news-panel')});}
  if(token!==routeToken)return;if(r.page==='home')pollHome(token);$('#connection').textContent='● Main 연결됨';
 }catch(e){if(token!==routeToken)return;$('#connection').textContent='○ 불러오기 실패';error(e.message);if(!$('#main [data-pane],#main .heading'))$('#main').innerHTML='<div class="empty"><h2>화면을 불러오지 못했습니다.</h2><p>연결 상태를 확인한 뒤 다시 시도하세요.</p><button type="button" data-action="reload">다시 시도</button><p><a href="/#home">작업 홈으로</a></p></div>';}
}

/* ---------- modal ---------- */
function showModal(html,wide=false){const d=$('#modal');if(!d.open)modalReturn=document.activeElement;d.className=wide?'wide':'';d.innerHTML=html;if(!d.open)d.showModal();}
function closeModal(){const d=$('#modal');if(d.querySelector('form')?.dataset.busy)return;if(d.open)d.close();}
function simpleModal(title,body){showModal('<div class="modal-top"><h2 id="modal-title">'+esc(title)+'</h2><button type="button" class="icon-btn" data-action="close" aria-label="닫기">×</button></div><div class="modal-body">'+body+'</div>');}
function updateDraft(patch){state.draft={...(state.draft||{}),...patch};keep('workspace-draft-v2',state.draft);}
function draftFromForm(form){if(form.dataset.mode!=='create')return;const data=new FormData(form);updateDraft({title:data.get('title'),goal:data.get('goal'),mode:data.get('mode'),roles:readRoles(form),preset:data.get('preset'),validation:data.get('validation'),retries:data.get('retries'),budget:data.get('budget')});}
function openNewTask(projectId){
 if(!state.defaults){toast('작업실을 불러온 뒤 다시 시도하세요.');return;}
 const d=state.draft||{};if(projectId!==undefined&&projectId!=='')d.board_id=projectId;if(d.board_id&&!board(d.board_id))d.board_id='';
 state.draft={title:'',goal:'',mode:'auto',preset:'python',validation:JSON.stringify(PRESETS.python),retries:'1',budget:'1800',...d,roles:d.roles||JSON.parse(JSON.stringify(state.defaults.roles))};keep('workspace-draft-v2',state.draft);
 newTaskId=newTaskId||crypto.randomUUID().replaceAll('-','');state.pre={};taskForm(null);projectChanged(state.draft.board_id,true);
}
function section(number,title,body,extra=''){return '<section class="form-section"><div class="section-title"><h3><span class="step-no">'+number+'</span>'+title+'</h3>'+extra+'</div>'+body+'</section>';}
function taskForm(task){
 const d=task?{title:task.title,goal:task.goal,roles:task.roles}:state.draft;
 const goal=section(1,'무엇을 만들까요?','<label>작업 이름<input name="title" aria-label="작업 이름" value="'+esc(d.title)+'" required maxlength="120" autocomplete="off" placeholder="예: 로그인 오류 안내 개선"></label><label>목표<textarea name="goal" aria-label="목표" maxlength="10000" required placeholder="무엇을 만들고, 어떤 상태가 되면 끝인지 적어 주세요.">'+esc(d.goal)+'</textarea><span class="hint">이미지는 ⌘V로 붙여넣습니다. Enter와 Shift+Enter는 줄바꿈입니다. 입력 중에는 저장하거나 시작하지 않습니다.</span></label><p class="hint">시장조사·아이디어 검증은 <a class="text-link" href="/#pm">PM·리서치</a>에서 합니다. 이 화면은 코드를 만드는 작업용이며 웹을 검색하지 않습니다.</p>');
 const team=section(task?2:4,'단계별 담당','<div id="task-roles">'+roleEditor(d.roles)+'</div>'+catalogNotes(),'<button type="button" class="quiet small" data-action="use-defaults">내 기본 팀 채우기</button>');
 const create=task?'':section(2,'어디에서 작업할까요?','<div class="with-button">'+pickerButton('task')+'<button type="button" class="quiet" data-action="project-add" aria-expanded="false" aria-controls="project-fields">＋ 프로젝트 등록</button></div><div id="project-fields" class="inline-panel" hidden><h4>프로젝트 등록</h4><div class="form-fields"><label>이름<input id="project-name" maxlength="120" aria-label="새 프로젝트 이름" autocomplete="off"></label><label>이 컴퓨터의 폴더 (절대 경로)<input id="project-path" aria-label="새 프로젝트 폴더" placeholder="/Users/name/Projects/my-app" spellcheck="false" autocomplete="off"></label></div><p class="hint">등록하면 칸반 기록의 프로젝트로도 연결됩니다. Git 저장소가 아니면 첫 실행 때 로컬 저장소와 최초 커밋을 안전하게 만듭니다. 작성 중인 목표와 담당은 그대로 유지됩니다.</p><p class="form-error" id="project-error" role="alert"></p><div class="actions"><button type="button" class="quiet" data-action="project-add">닫기</button><button type="button" data-action="project-save">프로젝트 등록</button></div></div><p class="notice-line" id="project-readout"></p>')+
  section(3,'어떻게 진행할까요?','<div class="equal"><label class="radio-card"><input type="radio" name="mode" value="auto"'+(d.mode!=='direct'?' checked':'')+'><span><strong>자동 진행</strong><small>AI가 준비·설계한 계획을 내가 승인하면 구현·테스트·검수까지 이어집니다.</small></span></label><label class="radio-card"><input type="radio" name="mode" value="direct"'+(d.mode==='direct'?' checked':'')+'><span><strong>직접 지휘</strong><small>작업을 저장하고 대화에서 담당에게 질문하거나 한 단계씩 지시합니다.</small></span></label></div>');
 const ready=task?'':section(5,'실행 준비','<div id="flow-options"><div class="execution-controls three"><label>검증 방법<select name="preset" aria-label="검증 방법">'+Object.entries(PRESET_NAMES).map(([k,v])=>'<option value="'+k+'"'+(k===d.preset?' selected':'')+'>'+v+'</option>').join('')+'</select></label><label>자동 수정 횟수<select name="retries" aria-label="자동 수정 횟수">'+[0,1,2].map(n=>'<option value="'+n+'"'+(String(n)===String(d.retries)?' selected':'')+'>'+n+'회</option>').join('')+'</select></label><label>누적 실행 시간<select name="budget" aria-label="누적 실행 시간">'+[[300,'5분'],[900,'15분'],[1800,'30분'],[3600,'60분']].map(([v,l])=>'<option value="'+v+'"'+(String(v)===String(d.budget)?' selected':'')+'>'+l+'</option>').join('')+'</select></label></div>'+validationEditor(d.validation,d.preset==='custom')+'</div><ul class="checks" id="preflight" aria-live="polite"></ul>');
 const summary=task?'':'<aside class="modal-summary" aria-label="시작 전 요약"><h3>시작 전 요약</h3><dl class="key-values" id="summary-values"></dl><h4>준비 상태</h4><ul class="checks compact" id="summary-checks"></ul><h4>진행 순서</h4><ol class="flow-order" id="summary-flow"></ol><p class="hint">담당과 모델은 이 작업에만 적용됩니다. 저장만 하면 아무것도 실행하지 않습니다.</p></aside>';
 showModal('<form id="task-form" class="modal-form" data-mode="'+(task?'edit':'create')+'" data-id="'+(task?task.id:newTaskId)+'" data-revision="'+(task?task.revision:0)+'" novalidate><div class="modal-top"><h2 id="modal-title">'+(task?'목표·담당 수정':'새 작업')+'</h2>'+(task?'':'<button type="button" class="quiet small" data-action="draft-clear">입력 지우기</button>')+'<button type="button" class="icon-btn" data-action="close" aria-label="닫기">×</button></div><div class="modal-body'+(task?'':' two')+'"><div class="modal-main">'+goal+create+team+ready+'</div>'+summary+'</div><div class="modal-actions"><p class="form-error" id="task-error" role="alert"></p><button type="button" class="quiet" data-action="close">취소</button>'+(task?'<button class="primary" type="submit" data-submit="save">변경 저장</button>':'<button type="submit" class="quiet" data-submit="save">준비만 저장</button><button class="primary" type="submit" data-submit="start">작업 시작 →</button>')+'</div></form>',!task);
 if(!task)updateSummary();$('#task-form [name="title"]').focus();
}
/* Start conditions are read from the server each time the project changes; none are assumed. */
async function projectChanged(id,initial=false){
 const form=$('#task-form');if(!form||form.dataset.mode!=='create')return;const b=board(id),stamp=state.pre.stamp=Symbol();
 refreshPicker('task');$('#project-readout').textContent=b?deviceLabel(b)+' · '+KIND[kindOf(b)]+' · '+b.directory+' — 별도 작업본에서 진행하고 원본 반영은 내 확인 뒤에 합니다.':'프로젝트를 선택하면 실행 위치와 적용 규칙을 확인합니다.';
 state.pre={stamp,loading:true};updateSummary();
 const pre={stamp};
 try{pre.access=await api('execution/access');}catch(e){pre.accessError=e.message;}
 if(b){
  try{pre.policy=(await api('execution/policies?board='+encodeURIComponent(id))).policy;}catch(e){pre.policyError=e.message;}
  try{pre.tools=(await api('execution/tools')).tools;}catch(e){pre.toolsError=e.message;}
  if(!state.legacy)try{pre.settings=await api('collaboration/project-settings?board='+encodeURIComponent(id));}catch(e){pre.settingsError=e.message;}
  try{const catalog=b.device_id?await api('execution/models?device='+b.device_id):state.mainCatalog;if(state.pre.stamp===stamp&&form.isConnected&&catalog!==state.catalog){const roles=readRoles(form);state.catalog=catalog;$('#task-roles').innerHTML=roleEditor(roles);}}catch(e){pre.catalogError=e.message;}
 }
 if(state.pre.stamp!==stamp||!form.isConnected)return;state.pre=pre;
 if(pre.settings?.validation&&(!initial||!state.draft.validationTouched)){form.elements.preset.value=Object.keys(PRESETS).find(k=>JSON.stringify(PRESETS[k])===JSON.stringify(pre.settings.validation))||'custom';form.elements.validation.value=JSON.stringify(pre.settings.validation);syncValidation(form);draftFromForm(form);}
 updateSummary();
}
function preflight(form){
 const b=board(state.draft?.board_id),pre=state.pre,auto=form.elements.mode.value==='auto',roles=readRoles(form),checks=[];
 const add=(label,level,text)=>checks.push({label,level,text});
 if(!b)add('프로젝트','block','프로젝트를 선택하세요.');
 else if(b.exists===false)add('프로젝트','block','이 컴퓨터에서 폴더를 찾을 수 없습니다: '+b.directory);
 else if(b.device_id&&!state.devices.find(d=>d.id===b.device_id)?.execution_granted)add('프로젝트','block','원격 컴퓨터의 AI 실행이 허용되지 않았습니다. 설정 › 컴퓨터에서 허용하세요.');
 else add('프로젝트','ok',b.name+' · '+deviceLabel(b));
 if(pre.loading)add('실행 권한','wait','확인 중…');
 else if(pre.accessError)add('실행 권한','block',pre.accessError);
 else if(!pre.access?.available)add('실행 권한','block','실행 관리자가 연결되지 않았습니다. 서버를 다시 시작하세요.');
 else if(!pre.access.authorized)add('실행 권한','block','이 브라우저에는 실행 권한이 없습니다. bin 폴더에서 ./kanban open으로 연 창에서 시작하세요. 저장은 할 수 있습니다.');
 else add('실행 권한','ok','이 브라우저에서 시작·중단할 수 있습니다.');
 if(b){
  if(pre.loading)add('적용 규칙','wait','확인 중…');
  else if(pre.policyError)add('적용 규칙','warn','규칙을 확인하지 못했습니다: '+pre.policyError);
  else add('적용 규칙',pre.policy?'ok':'info',pre.policy?'공통 규칙 v'+pre.policy.version+'을 이 작업에 고정합니다.':'승인한 공통 규칙이 없습니다. 기본 강제 정책(작업본 수정·확인 후 반영·검증 시 네트워크 차단)만 적용합니다.');
  if(pre.loading)add('도구','wait','확인 중…');
  else if(pre.toolsError)add('도구','warn','도구함을 확인하지 못했습니다: '+pre.toolsError);
  else{const enabled=(pre.tools||[]).filter(t=>t.enabled).length;add('도구','info',enabled?'사용 중인 도구 '+enabled+'개 · AI 작업 준비가 검증을 통과한 도구만 골라 배정합니다.':'등록해 켜 둔 도구가 없습니다. 기본 파일 읽기·편집과 검증 명령으로 진행합니다.');}
 }
 const members=Object.entries(roles).flatMap(([r,a])=>[a,...(a.additional||[])].map((m,i)=>[ROLE[r]+(i?' '+(i+1):''),m]));
 const missing=members.filter(([,m])=>m.tool==='ollama'&&!m.model),unknown=members.filter(([,m])=>!modelChoices(m.tool).some(x=>x.value===m.model));
 if(pre.catalogError)add('담당 모델','warn','원격 모델 목록을 확인하지 못했습니다: '+pre.catalogError);
 else if(missing.length)add('담당 모델','block',missing.map(x=>x[0]).join(', ')+': Ollama 모델을 선택하세요.');
 else if(unknown.length)add('담당 모델','warn',unknown.map(x=>x[0]).join(', ')+': 현재 목록에 없는 모델입니다. 실행 시 실패할 수 있습니다.');
 else add('담당 모델','ok','담당 '+members.length+'명 · 현재 모델 목록에서 확인됨');
 let validation=null;
 if(auto){try{validation=JSON.parse(form.elements.validation.value);if(!Array.isArray(validation)||!validation.length||validation.some(v=>typeof v!=='string'||!v))throw 0;add('검증 명령','ok',validation.join(' '));}catch{validation=null;add('검증 명령','block','검증 명령은 ["python3","-m","unittest"] 같은 문자열 배열이어야 합니다.');}}
 return {checks,validation,roles,auto,board:b,ready:!checks.some(c=>['block','wait'].includes(c.level))};
}
function checkItems(checks){const sign={ok:'✓',info:'·',warn:'!',block:'✕',wait:'…'};return checks.map(c=>'<li class="check-'+c.level+'"><span aria-hidden="true">'+sign[c.level]+'</span><div><b>'+esc(c.label)+'</b><p>'+esc(c.text)+'</p></div></li>').join('');}
function updateSummary(){
 const form=$('#task-form');if(!form||form.dataset.mode!=='create'||!state.draft)return;const p=preflight(form),members=r=>[p.roles[r],...(p.roles[r].additional||[])];
 $('#flow-options').hidden=!p.auto;$('#preflight').innerHTML=checkItems(p.checks);$('#summary-checks').innerHTML=checkItems(p.checks.filter(c=>c.level!=='info'));
 $('#summary-values').innerHTML=[['프로젝트',p.board?p.board.name:'선택 필요'],['실행 위치',p.board?deviceLabel(p.board):'—'],['진행 방식',p.auto?'자동 진행':'직접 지휘'],...Object.keys(ROLE).map(r=>[ROLE[r],members(r).map(a=>TOOL[a.tool]+' · '+modelName(a)+' · '+effortName(a)).join('\n')]),...(p.auto?[['검증',p.validation?p.validation.join(' '):'확인 필요']]:[])].map(([k,v])=>'<dt>'+k+'</dt><dd>'+esc(v)+'</dd>').join('');
 $('#summary-flow').innerHTML=(p.auto?['AI 작업 준비 · 필요한 직군과 도구 구성','설계 · 작업 계획 작성','내 계획 승인 (승인 전에는 구현하지 않음)','구현 → 검증 명령 → AI 테스트·검수','내 변경 확인 후 원본 반영']:['작업 저장 (실행하지 않음)','대화에서 질문하거나 단계별로 지시','원할 때 자동 진행으로 전환 가능']).map(s=>'<li>'+s+'</li>').join('');
 const start=form.querySelector('[data-submit="start"]');start.disabled=!!form.dataset.busy||!p.ready;start.textContent=p.auto?'작업 시작 →':'저장하고 대화 열기 →';start.title=p.ready?'':'준비 상태에서 막힌 항목을 먼저 해결하세요.';
}
async function saveForm(form,action){
 if(form.dataset.busy)return;form.dataset.busy='true';const buttons=[...form.querySelectorAll('button')];const before=buttons.map(b=>b.disabled);buttons.forEach(b=>b.disabled=true);const fields=[...form.querySelectorAll('input,select,textarea')];const previous=fields.map(f=>f.disabled);const message=form.querySelector('#task-error')||form.querySelector('.form-error');message.textContent='';
 // The action reads its snapshot before the fields are disabled; the request is fixed from then on.
 try{const promise=action();fields.forEach(f=>f.disabled=true);await promise;}catch(e){message.textContent=e.message;}finally{delete form.dataset.busy;buttons.forEach((b,i)=>b.disabled=before[i]);fields.forEach((f,i)=>f.disabled=previous[i]);if(form.isConnected&&form.id==='task-form'&&state.draft)updateSummary();}
}
document.addEventListener('submit',e=>{
 const form=e.target;if(!['task-form','defaults-form','verify-form','project-form'].includes(form.id))return;e.preventDefault();
 if(form.id==='defaults-form'){saveForm(form,async()=>{const payload={roles:readRoles(form),revision:Number(form.dataset.revision)};const result=await api('collaboration/defaults','POST',payload);state.defaults=result;form.dataset.revision=result.revision;toast('기본 팀을 Main에 저장했습니다.');});return;}
 if(form.id==='verify-form'){saveForm(form,async()=>{let validation;try{validation=JSON.parse(form.elements.validation.value);}catch{throw new Error('검증 명령은 문자열 배열(JSON)로 입력하세요.');}await api('collaboration/project-settings','POST',{board_id:form.dataset.board,validation,...(form.querySelector('[name=browser-on]')?{browser:WorkspaceAutomation.readBrowser(form)}:{})});toast('검증 기준을 저장했습니다.');load();});return;}
 if(form.id==='project-form'){saveForm(form,async()=>{const created=await api('boards','POST',{name:form.elements.name.value.trim(),directory:form.elements.directory.value.trim()});$('#modal').close();toast('프로젝트를 등록했습니다. 칸반 기록에도 연결됩니다.');navigate('project/'+created.id);});return;}
 const start=e.submitter?.dataset.submit==='start',editing=form.dataset.mode==='edit';
 for(const name of ['title','goal'])if(!form.elements[name].value.trim()){$('#task-error').textContent=(name==='title'?'작업 이름':'목표')+'을 입력하세요.';form.elements[name].focus();return;}
 if(!editing&&!state.draft.board_id){$('#task-error').textContent='프로젝트를 선택하세요.';$('.picker[data-picker="task"] .picker-button').focus();return;}
 saveForm(form,async()=>{
  const data=new FormData(form),payload={title:String(data.get('title')).trim(),goal:String(data.get('goal')).trim(),roles:readRoles(form)};
  if(editing){payload.revision=Number(form.dataset.revision);const task=await api('collaboration/tasks/'+form.dataset.id,'PATCH',payload);$('#modal').close();toast('목표와 담당을 저장했습니다.');navigate('task/'+task.id);return;}
  const check=preflight(form);if(start&&!check.ready)throw new Error('준비 상태에서 막힌 항목을 먼저 해결하세요.');
  payload.id=form.dataset.id;payload.board_id=state.draft.board_id;
  const flow={validation:check.validation,max_retries:Number(data.get('retries')),max_seconds:Number(data.get('budget')),max_runs:Object.values(payload.roles).some(a=>a.additional?.length)?20:12};
  const task=await api('collaboration/tasks','POST',payload);let failure=null;
  if(start&&check.auto){flowRequestId=flowRequestId||crypto.randomUUID().replaceAll('-','');try{await api('execution/flows/'+task.id,'POST',{id:flowRequestId,revision:task.revision,preparation:true,...flow});}catch(err){failure=err.message;}}
  state.draft=null;keep('workspace-draft-v2',null);newTaskId=flowRequestId=null;$('#modal').close();
  toast(failure?'작업은 저장했지만 시작하지 못했습니다.':!start?'작업을 준비 상태로 저장했습니다. 아직 아무것도 실행하지 않았습니다.':check.auto?'작업을 시작했습니다. AI가 작업 준비를 진행합니다.':'작업을 저장했습니다. 대화에서 지시하세요.');
  if(!start){if(route().page==='home')load();else navigate('home');return;}
  navigate('task/'+task.id+(check.auto?'':'/chat'));if(failure)state.pendingStartError=failure;
 });
});
document.addEventListener('click',async e=>{
 if(!e.target.closest('.picker'))closePickers();
 const option=e.target.closest('[data-picker-value]');if(option){const picker=option.closest('.picker'),name=picker.dataset.picker;closePickers(true);pickerHandlers[name](option.dataset.pickerValue);return;}
 const b=e.target.closest('[data-action]');if(!b||b.disabled)return;const action=b.dataset.action;
 try{
 if(action==='picker-toggle'){const picker=b.closest('.picker');if(picker.querySelector('.picker-pop').hidden)openPicker(picker);else closePickers(true);return;}
 if(action==='task-filter'){state.filter=b.dataset.filter;if(state.legacy)paintHome();else await loadHome();$('[data-filter="'+state.filter+'"]')?.focus();return;}
 if(action==='reload'){await load();return;}
 if(action==='refresh-models'){const token=routeToken;b.disabled=true;try{const value=await api('collaboration/models/refresh','POST',{});if(token!==routeToken)return;state.mainCatalog=value;applyCatalog(value);pollCatalog();toast(value.refreshing?'모델 목록을 확인하고 있습니다.':'최근 조회한 목록입니다. 잠시 뒤 다시 시도하세요.');}finally{b.disabled=false;}return;}
 if(action==='close'){closeModal();return;}
 if(action==='new'){openNewTask(route().page==='home'?state.homeProject:route().page==='project'?route().id:undefined);return;}
 if(action==='project-task'){openNewTask(b.dataset.project);return;}
 if(action==='draft-clear'){state.draft=null;keep('workspace-draft-v2',null);newTaskId=null;openNewTask(route().page==='home'?state.homeProject:undefined);toast('입력을 지웠습니다.');return;}
 if(action==='edit'){state.catalog=state.catalog||state.mainCatalog;taskForm(state.task);return;}
 if(action==='more'){const token=routeToken,query=tasksQuery(),request=homeRequest;b.disabled=true;try{const value=await api(tasksQuery(state.next));if(token!==routeToken||query!==tasksQuery()||request!==homeRequest)return;const ids=new Set(state.tasks.map(t=>t.id));state.tasks.push(...value.tasks.filter(t=>!ids.has(t.id)));state.next=value.next_offset;paintHome();}finally{b.disabled=false;}return;}
 if(action==='project-tasks-more'){b.disabled=true;try{await loadProjectTasks(board(route().id),routeToken,Number(b.dataset.offset));}finally{if(b.isConnected)b.disabled=false;}return;}
 if(action==='archive-task'){const t=state.task;b.disabled=true;try{await api('collaboration/tasks/'+t.id,'PATCH',{archived:!t.archived,revision:t.revision});toast(t.archived?'보관을 해제했습니다.':'작업을 보관함으로 옮겼습니다.');if(t.archived)await load();else navigate('archive');}finally{b.disabled=false;}return;}
 if(action==='restore'){b.disabled=true;try{await api('collaboration/tasks/'+b.dataset.task,'PATCH',{archived:false,revision:Number(b.dataset.revision)});toast('작업 목록으로 복원했습니다.');await load();}finally{if(b.isConnected)b.disabled=false;}return;}
 if(action==='archive-more'){const value=await api('collaboration/tasks?archived=1&offset='+state.archiveNext);state.archive.push(...value.tasks);state.archiveNext=value.next_offset;$('#main').innerHTML=archivePage();return;}
 if(action==='use-defaults'){b.disabled=true;try{const latest=await api('collaboration/defaults');state.defaults=latest;$('#task-roles').innerHTML=roleEditor(latest.roles);const form=$('#task-form');draftFromForm(form);updateSummary();toast('기본 팀을 채웠습니다.');}finally{b.disabled=false;}return;}
 if(action==='project-add'){const panel=$('#project-fields'),open=panel.hidden;panel.hidden=!open;$$('[data-action="project-add"][aria-controls]').forEach(n=>n.setAttribute('aria-expanded',String(open)));if(open)$('#project-name').focus();else $('[data-action="project-add"][aria-controls]').focus();return;}
 if(action==='project-save'){const name=$('#project-name').value.trim(),directory=$('#project-path').value.trim();b.disabled=true;$('#project-error').textContent='';try{const created=await api('boards','POST',{name,directory});const fresh=await api('collaboration/projects');state.projects=fresh.projects;if(!board(created.id))state.projects.push(created);$('#project-fields').hidden=true;$('#project-name').value=$('#project-path').value='';updateDraft({board_id:created.id});await projectChanged(created.id);toast('프로젝트를 등록하고 선택했습니다.');}catch(err){$('#project-error').textContent=err.message;}finally{b.disabled=false;}return;}
 if(action==='project-register'){simpleModal('프로젝트 등록','<form id="project-form"><label>프로젝트 이름<input name="name" required maxlength="120" autocomplete="off" placeholder="예: 나의 앱"></label><label>이 컴퓨터의 폴더 (절대 경로)<input name="directory" required spellcheck="false" autocomplete="off" placeholder="/Users/name/Projects/my-app"></label><p class="hint">등록하면 작업과 칸반 기록에 함께 연결됩니다. Git 저장소가 아닌 폴더는 첫 실행 때 로컬 저장소와 최초 커밋을 안전하게 만듭니다. 폴더의 파일은 등록만으로 바뀌지 않습니다.</p><p class="form-error" role="alert"></p><div class="actions"><button type="button" class="quiet" data-action="close">취소</button><button type="submit" class="primary">프로젝트 등록</button></div></form>');$('#project-form [name=name]').focus();return;}
 if(action==='project-more'){state.projectLimit+=60;$('#project-list').innerHTML=projectCards();return;}
 if(action==='verify-clear'){const form=$('#verify-form');await api('collaboration/project-settings','POST',{board_id:form.dataset.board,validation:null,...(form.querySelector('[name=browser-on]')?{browser:null}:{})});toast('저장한 검증 기준을 지웠습니다.');await load();return;}
 if(action==='notification-toggle'||action==='notification-test'){b.disabled=true;try{drawNotifications(await api('execution/notifications','POST',action==='notification-test'?{test:true}:{enabled:b.dataset.enabled==='true'}));toast(action==='notification-test'?'시험 알림을 보냈습니다.':'알림 설정을 저장했습니다.');}finally{b.disabled=false;}return;}
 if(action==='collection-toggle'){b.disabled=true;await api('collection','POST',{enabled:b.dataset.enabled==='true'});toast('기록 수집 설정을 저장했습니다.');await load();return;}
 if(action==='search'){simpleModal('작업실 검색','<input id="global-search" type="search" aria-label="작업·프로젝트 검색" placeholder="작업·프로젝트 이름으로 검색" autocomplete="off"><div class="modal-list" id="global-results" aria-live="polite"><p class="hint">검색어를 입력하세요.</p></div>');$('#global-search').focus();return;}
 if(action==='attention'){simpleModal('내 확인이 필요한 일',state.attentionAll?'<div class="modal-list">'+(state.attentionAll.map(t=>'<a href="/#'+taskHref(t)+'"><span class="tag attention">'+esc(taskStatus(t))+'</span><b>'+esc(t.title)+'</b><small>'+esc(projectName(t.board_id))+' · '+ago(t.updated_at)+'</small></a>').join('')||'<p class="hint">모두 확인했습니다.</p>')+'</div>':needsServer('확인이 필요한 작업'));return;}
 }catch(err){const target=$('#modal').open?($('#task-error')||$('#modal .form-error')):null;if(target)target.textContent=err.message;else error(err.message);}
});
async function globalSearch(query){const q=query.trim(),host=$('#global-results');if(!host)return;if(!q){host.innerHTML='<p class="hint">검색어를 입력하세요.</p>';return;}
 try{const [active,archived]=await Promise.all([api('collaboration/tasks?archived=0'+(state.legacy?'':'&q='+encodeURIComponent(q))),api('collaboration/tasks?archived=1'+(state.legacy?'':'&q='+encodeURIComponent(q)))]);if($('#global-search')?.value.trim()!==q)return;
  const match=t=>!state.legacy||(t.title+' '+projectName(t.board_id)).toLowerCase().includes(q.toLowerCase()),tasks=[...active.tasks,...archived.tasks].filter(match).slice(0,20),projects=state.projects.filter(p=>(p.name+' '+p.directory).toLowerCase().includes(q.toLowerCase())).sort((a,b)=>(kindOf(a)==='project'?0:1)-(kindOf(b)==='project'?0:1)).slice(0,10);
  host.innerHTML=tasks.map(t=>'<a href="/#'+taskHref(t)+'"><b>'+esc(t.title)+'</b><small>작업 · '+esc(projectName(t.board_id))+' · '+esc(taskStatus(t))+'</small></a>').join('')+projects.map(p=>'<a href="/#project/'+esc(p.id)+'"><b>'+esc(p.name)+'</b><small>'+KIND[kindOf(p)]+' · '+esc(p.directory)+'</small></a>').join('')||'<p class="hint">검색 결과가 없습니다.</p>';
 }catch(e){host.innerHTML='<p class="form-error">'+esc(e.message)+'</p>';}
}
document.addEventListener('change',e=>{
 const form=e.target.closest('#task-form');
 if(e.target.id==='project-worktrees'){state.projectWorktrees=e.target.checked;state.projectLimit=60;$('#project-list').innerHTML=projectCards();return;}
 if(e.target.name==='preset'&&e.target.form){const input=e.target.form.elements.validation;if(PRESETS[e.target.value])input.value=JSON.stringify(PRESETS[e.target.value]);else{const details=input.closest('details');if(details)details.open=true;input.focus();}syncValidation(e.target.form);if(form)updateDraft({validationTouched:true});}
 const row=e.target.closest('.role-row');
 if(row){const r=row.dataset.role,key=row.dataset.key||r,index=Number(row.dataset.member||0),tool=row.querySelector('[name="'+key+'-tool"]').value;
  if(e.target.name!==key+'-effort'){const model=e.target.name===key+'-tool'?'':row.querySelector('[name="'+key+'-model"]').value;const choices=modelChoices(tool).find(m=>m.value===model)?.efforts||['medium'];const effort=choices.includes('medium')?'medium':choices.includes('default')?'default':choices[0];const name=e.target.name,parent=row.parentElement;row.outerHTML=roleRow(r,{tool,model,effort},index);parent.querySelector('[name="'+name+'"]').focus();}}
 if(form){draftFromForm(form);updateSummary();}
});
document.addEventListener('input',e=>{
 const id=e.target.id;
 if(id==='task-search'){state.search=e.target.value;clearTimeout(searchTimer);if(state.legacy)$('#tasks').innerHTML=taskCards();else searchTimer=setTimeout(()=>loadHome(),250);return;}
 if(id==='project-search'){state.projectSearch=e.target.value;state.projectLimit=60;$('#project-list').innerHTML=projectCards();return;}
 if(id==='archive-search'){state.archiveSearch=e.target.value;$('#archive-list').innerHTML=archiveCards();return;}
 if(id==='global-search'){clearTimeout(searchTimer);searchTimer=setTimeout(()=>globalSearch(e.target.value),200);return;}
 if(e.target.matches('.picker-pop input[type=search]')){pickerList(e.target.closest('.picker'));return;}
 if(e.target.name==='validation'&&e.target.form){const f=e.target.form;f.elements.preset.value=Object.keys(PRESETS).find(k=>JSON.stringify(PRESETS[k])===e.target.value.replace(/\s+/g,''))||'custom';syncValidation(f);}
 const form=e.target.closest('#task-form');if(form){if(e.target.name==='validation'){updateDraft({validationTouched:true});form.elements.preset.value=Object.keys(PRESETS).find(k=>JSON.stringify(PRESETS[k])===e.target.value.replace(/\s+/g,''))||'custom';}draftFromForm(form);updateSummary();}
});
document.addEventListener('keydown',e=>{
 if((e.metaKey||e.ctrlKey)&&e.key.toLowerCase()==='k'){e.preventDefault();if(!$('#modal').open)$('[data-action="search"]').click();return;}
 const composing=e.isComposing||e.keyCode===229;
 if(e.key==='Escape'){if(composing)return;if(closePickers(true)){e.preventDefault();return;}const panel=$('#project-fields');if(panel&&!panel.hidden){e.preventDefault();panel.hidden=true;$$('[data-action="project-add"][aria-controls]').forEach(n=>n.setAttribute('aria-expanded','false'));$('[data-action="project-add"][aria-controls]').focus();return;}if($('#modal').open){e.preventDefault();closeModal();}return;}
 const pop=e.target.closest('.picker-pop');
 if(pop&&['ArrowDown','ArrowUp'].includes(e.key)){e.preventDefault();const options=[...pop.querySelectorAll('.picker-option')],index=options.indexOf(document.activeElement);(options[e.key==='ArrowDown'?Math.min(index+1,options.length-1):index-1]||pop.querySelector('input[type=search]')).focus();return;}
 if(e.key!=='Enter'||composing)return;
 if(pop&&e.target.matches('input[type=search]')){e.preventDefault();pop.querySelector('.picker-option')?.click();return;}
 // Single-line fields never submit the task form: Enter moves on, so an IME commit cannot start work.
 if(e.target.closest('#task-form')&&e.target.matches('input:not([type=radio]):not([type=checkbox])')){e.preventDefault();if(e.target.name==='title')e.target.form.elements.goal.focus();else if(e.target.id==='project-name')$('#project-path').focus();else if(e.target.id==='project-path')$('[data-action="project-save"]').click();}
});
$('#modal').addEventListener('close',()=>{$('#modal').replaceChildren();state.catalog=route().page==='task'&&state.task&&board(state.task.board_id)?.device_id?state.catalog:state.mainCatalog||state.catalog;if(modalReturn?.isConnected)modalReturn.focus();modalReturn=null;});
$('#modal').addEventListener('cancel',e=>{const panel=$('#project-fields');if($('#modal form')?.dataset.busy||$('.picker-pop:not([hidden])')||(panel&&!panel.hidden))e.preventDefault();});
$('#modal').addEventListener('click',e=>{if(e.target.closest('a[href^="/#"]'))closeModal();});
window.addEventListener('hashchange',async()=>{
 await WorkspaceExecution.consumeAccess(api).catch(e=>error(e.message));if($('#modal').open)$('#modal').close();const r=route();
 if(r.page==='task'&&state.mounted===r.id&&$('[data-pane]')){showTaskTab(r.tab,true);return;}
 await load();window.scrollTo(0,0);$('#main').focus({preventScroll:true});if(state.pendingStartError&&route().page==='task'){state.startError=state.pendingStartError;state.pendingStartError=null;$('.tabs')?.insertAdjacentHTML('afterend','<div class="notice" role="alert"><b>작업은 저장했지만 시작하지 못했습니다.</b> '+esc(state.startError)+' 아래에서 조건을 확인한 뒤 다시 시작하세요.</div>');}
});
document.addEventListener('visibilitychange',()=>document.body.classList.toggle('page-hidden',document.hidden));
document.addEventListener('click',e=>{const button=e.target.closest('[data-role-add],[data-role-remove]');if(!button||button.disabled)return;const group=button.closest('[data-role-group]'),r=group.dataset.roleGroup,assignment=readRoleGroup(group,r);const members=[assignment,...(assignment.additional||[])];delete assignment.additional;const adding=button.hasAttribute('data-role-add'),at=Number(button.dataset.roleRemove);if(adding){if(members.length>=4)return;const tool=members[0].tool==='claude'?'codex':'claude';const model=modelChoices(tool)[0];members.push({tool,model:model?.value||'',effort:!model||model.efforts.includes('medium')?'medium':model.efforts[0]});}else members.splice(at,1);const value={...members[0]};if(members.length>1)value.additional=members.slice(1);const parent=group.parentElement;group.outerHTML=roleGroup(r,value);const fresh=parent.querySelector('[data-role-group="'+r+'"]');(adding?fresh.querySelector('.role-row:last-of-type select'):fresh.querySelector('[data-role-add]')||fresh.querySelector('select'))?.focus();const form=fresh.closest('#task-form');if(form){draftFromForm(form);updateSummary();}});
WorkspaceExecution.consumeAccess(api).then(load).catch(async e=>{await load();error(e.message);});

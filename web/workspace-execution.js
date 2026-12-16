/* Main execution UI: durable server cursor, never sends a prompt on reconnect. */
'use strict';
const WorkspaceExecution = (() => {
  const labels={preparing:'작업본 준비 중',running:'AI 실행 중',stopping:'중단 중',stopped:'중단됨',succeeded:'AI 응답 완료',failed:'실행 실패',interrupted:'연결된 서버 종료'};
  const roles={plan:'설계',code:'구현',test:'테스트',review:'검수'};
  const active=r=>r&&['preparing','running','stopping'].includes(r.status);
  let timer, generation=0;
  function reset(){clearTimeout(timer);generation++;}
  async function consumeAccess(api){
    if(!location.hash.startsWith('#access='))return;
    const token=location.hash.slice(8);
    history.replaceState(null,'',location.pathname+location.search+'#home');
    await api('execution/access','POST',{token});
  }
  async function mount({api,task,esc,toolName,modelName,effortName,catalog,locationLabel='Main'}){
    if(!task)return;
    reset();const gen=generation,host=document.querySelector('#execution-panel');if(!host)return;
    const alive=()=>gen===generation&&host.isConnected;
    let access,runs=[],selected=null,cursor=0,pending='',raw='',readable='',viewRaw=false,busy=false,requestId=null,requestFingerprint=null,images=[],polling=false,followLatest=true;
    const limit=200000;
    host.innerHTML='<div class="row between"><h2>대화·직접 실행</h2><span class="tag">'+esc(locationLabel)+'</span></div><p class="hint">담당 한 명에게 질문하거나 한 단계를 직접 지시합니다. 여러 테스트·검수 담당의 병렬 검토는 자동 진행에서 합니다. "AI 응답 완료"는 그 실행의 답변이 끝났다는 뜻이며, 개발 작업의 완료(검증·반영)와는 다릅니다.</p><div id="execution-access" class="notice">실행 권한 확인 중…</div><div class="run-history"><div class="execution-controls"><label>보고 있는 실행<select id="run-history" aria-label="실행 기록"><option value="">실행 기록 없음</option></select></label><div class="run-state"><b id="run-status" role="status">실행 전</b><button type="button" id="run-stop" disabled>실행 중단</button></div></div><p id="run-info" class="hint run-path"></p><div class="run-request" id="run-request" hidden></div><div class="row between run-log-tools"><button type="button" id="run-follow" class="run-follow" aria-pressed="true">최신 실행 따라가는 중</button><span class="hint">받은 출력은 Main에 저장됩니다.</span><button type="button" id="run-diff" disabled>작업본 변경 보기</button><button type="button" id="run-view">원본 출력 보기</button></div><pre id="run-log" tabindex="0" aria-label="AI 실행 출력">아직 실행하지 않았습니다.</pre><pre id="run-patch" class="run-patch" aria-label="직접 실행 변경 코드" hidden></pre><p id="run-log-note" class="hint"></p></div><div class="composer"><label>질문 또는 추가 지시<textarea id="run-instruction" class="run-instruction" maxlength="10000" aria-label="추가 질문·지시" placeholder="확인하거나 수정할 내용을 적으세요. 비워 두고 실행하면 작업 목표를 사용합니다. 이미지는 ⌘V로 붙여넣습니다."></textarea></label><div id="run-images" class="run-images" aria-label="첨부할 이미지" hidden></div><div class="execution-controls"><label>실행 단계<select id="run-role" aria-label="실행 단계">'+Object.entries(roles).map(([k,v])=>'<option value="'+k+'">'+v+'</option>').join('')+'</select></label><label>작업 권한<select id="run-mode" aria-label="작업 권한"><option value="worktree">별도 Git 작업본에서 수정</option><option value="read-only">읽기 전용</option></select></label></div><div id="run-selection" class="execution-controls"><label>실행 AI<select id="run-tool" aria-label="실행 AI">'+['claude','codex','ollama'].map(k=>'<option value="'+k+'">'+toolName[k]+'</option>').join('')+'</select></label><label>실행 모델<select id="run-model" aria-label="실행 모델"></select></label><label>실행 노력<select id="run-effort" aria-label="실행 노력"></select></label></div><p id="run-assignment" class="hint"></p><p class="hint">Git이 없으면 로컬 저장소와 최초 커밋을 자동으로 만듭니다. 기존 저장소의 미커밋 변경은 먼저 정리하세요. Claude는 파일 읽기·편집만 허용하며 셸 명령은 실행하지 않습니다.</p><p id="run-error" class="form-error" role="alert"></p><div class="actions"><span class="muted">실행하면 선택한 AI의 사용량이 소모됩니다.</span><button type="button" id="run-question" disabled>질문만 하기</button><button type="button" id="run-continue" disabled>선택한 기록 이어받기</button><button type="button" id="run-start" class="primary" disabled>새 작업본으로 실행</button></div></div>';
    const runsHost=document.querySelector('#runs-panel');let runsKey='';
    if(runsHost)runsHost.innerHTML='<div class="row between"><h2>실행 기록</h2><span class="tag" id="runs-count">확인 중</span></div><p class="hint">단계별 실행과 담당 모델, 종료 상태입니다. 출력 보기를 누르면 대화 탭에서 그 실행의 출력을 엽니다.</p><div id="runs-table"></div>';
    const duration=r=>{if(!r.finished_at)return active(r)?'진행 중':'—';const s=Math.max(0,Math.round((new Date(r.finished_at)-new Date(r.created_at))/1000));return (s>=60?Math.floor(s/60)+'분 ':'')+(s%60)+'초';};
    function drawRuns(){if(!runsHost||!runsHost.isConnected)return;const key=JSON.stringify(runs.map(r=>[r.id,r.status,r.finished_at,r.failure_kind]));if(key===runsKey)return;runsKey=key;runsHost.querySelector('#runs-count').textContent='실행 '+runs.length+'회';runsHost.querySelector('#runs-table').innerHTML=runs.length?'<div class="table-wrap"><table class="data-table"><thead><tr><th>시작</th><th>단계</th><th>담당·모델</th><th>상태</th><th>소요</th><th><span class="sr-only">출력</span></th></tr></thead><tbody>'+runs.map(r=>'<tr><td>'+esc(new Date(r.created_at).toLocaleString('ko-KR'))+'</td><td>'+esc(roles[r.role]||r.role)+(r.flow_id?' <small>자동</small>':' <small>직접</small>')+'</td><td>'+esc(toolName[r.tool]||r.tool)+(r.tool==='validator'?'':'<br><small>'+esc(modelName(r))+'</small>')+'</td><td><span class="tag '+(active(r)?'running':r.status==='succeeded'?'':'attention')+'">'+esc(r.failure_kind==='quota'?'사용 한도':r.failure_kind==='rate_limit'?'호출 제한':r.tool==='validator'&&r.status==='succeeded'?'검증 통과':r.tool==='validator'&&r.status==='failed'?'검증 실패':labels[r.status]||r.status)+'</span></td><td>'+duration(r)+'</td><td><button type="button" class="quiet small" data-run="'+esc(r.id)+'">출력 보기</button></td></tr>').join('')+'</tbody></table></div>':'<p class="hint">아직 실행 기록이 없습니다. 자동 진행을 시작하거나 대화에서 직접 실행하면 여기에 쌓입니다.</p>';runsHost.querySelectorAll('[data-run]').forEach(b=>b.onclick=()=>{document.dispatchEvent(new CustomEvent('workspace-tab',{detail:'chat'}));followLatest=false;followLabel();choose(b.dataset.run);tick();});}
    const q=s=>host.querySelector(s);
    function message(text=''){q('#run-error').textContent=text;}
    /* Pasted images stay in this tab until the instruction is sent. Drawn on a canvas: the page allows no blob: images. */
    function drawImages(){
      const box=q('#run-images');box.hidden=!images.length;box.replaceChildren(...images.map((image,i)=>{
        const item=document.createElement('span'),remove=document.createElement('button');item.className='run-image';
        remove.type='button';remove.textContent='×';remove.setAttribute('aria-label','이미지 '+(i+1)+' 빼기');
        remove.onclick=()=>{if(busy)return;images=images.filter(other=>other!==image);message();drawImages();q('#run-instruction').focus();};
        item.append(image.canvas,remove);return item;}));
    }
    async function attach(files){
      message();
      for(const file of files){
        if(!['image/png','image/jpeg','image/gif','image/webp'].includes(file.type)){message('PNG·JPEG·GIF·WebP 이미지만 첨부할 수 있습니다.');continue;}
        if(file.size>10*1024*1024){message('이미지는 한 장에 10MB까지 첨부할 수 있습니다.');continue;}
        try{
          const bitmap=await createImageBitmap(file),scale=Math.min(1,192/Math.max(bitmap.width,bitmap.height)),canvas=document.createElement('canvas');
          canvas.width=Math.max(1,Math.round(bitmap.width*scale));canvas.height=Math.max(1,Math.round(bitmap.height*scale));
          canvas.getContext('2d').drawImage(bitmap,0,0,canvas.width,canvas.height);canvas.setAttribute('role','img');canvas.setAttribute('aria-label','붙여넣은 이미지 '+bitmap.width+'×'+bitmap.height);bitmap.close();
          if(!alive())return;
          if(images.length>=5){message('이미지는 한 번에 5장까지 첨부할 수 있습니다.');break;}
          images.push({file,canvas});
        }catch{message('이미지를 읽지 못했습니다. 다시 복사해 주세요.');}
      }
      if(alive())drawImages();
    }
    const encoded=file=>new Promise((resolve,reject)=>{const reader=new FileReader();reader.onload=()=>resolve(reader.result.slice(reader.result.indexOf(',')+1));reader.onerror=()=>reject(new Error('이미지를 읽지 못했습니다.'));reader.readAsDataURL(file);});
    const imageUrl=(id,name)=>'/api/execution/attachment?task='+encodeURIComponent(id)+'&name='+encodeURIComponent(name);
    function drawRequest(){
      const box=q('#run-request'),sent=selected.attachments||[],key=selected.id+sent.length;
      box.hidden=!selected.instruction&&!sent.length;if(box.dataset.key===key)return;box.dataset.key=key;
      box.textContent='내 지시'+(selected.instruction?'\n'+selected.instruction:'');
      if(sent.length)box.insertAdjacentHTML('beforeend','<span class="run-images">'+sent.map((name,i)=>'<a class="run-image" href="'+esc(imageUrl(selected.task_id,name))+'" target="_blank" rel="noopener"><img src="'+esc(imageUrl(selected.task_id,name))+'" alt="첨부 이미지 '+(i+1)+'"></a>').join('')+'</span>');
    }
    function selectedAssignment(){return {tool:q('#run-tool').value,model:q('#run-model').value,effort:q('#run-effort').value};}
    function assignment(reset=true){
      const a=reset?task.roles[q('#run-role').value]:selectedAssignment();
      if(reset)q('#run-tool').value=a.tool;
      const models=catalog.tools[a.tool]?.models||[];
      q('#run-model').innerHTML=models.map(m=>'<option value="'+esc(m.value)+'">'+esc(m.label)+'</option>').join('');
      if(!models.some(m=>m.value===a.model))q('#run-model').add(new Option(a.model+' · 이전 저장값',a.model));
      q('#run-model').value=a.model;efforts(a.effort);controls();
    }
    function efforts(preferred='medium'){
      const tool=q('#run-tool').value,model=q('#run-model').value;
      const values=catalog.tools[tool]?.models.find(m=>m.value===model)?.efforts||['medium'];
      q('#run-effort').innerHTML=values.map(v=>'<option value="'+esc(v)+'">'+esc(catalog.effort_labels[v]||v)+'</option>').join('');
      q('#run-effort').value=values.includes(preferred)?preferred:values[0];
      q('#run-assignment').textContent='이번 실행에 적용합니다. 저장한 역할 기본값은 유지합니다.';controls();
    }
    function controls(){
      const running=runs.some(active),locked=host.dataset.flowLocked==='true',a=selectedAssignment();
      const blocked=busy||!access?.authorized||!access?.available||task.archived||running||locked;
      q('#run-question').disabled=blocked;
      q('#run-start').disabled=blocked||!['claude','codex','ollama'].includes(a.tool);
      q('#run-continue').disabled=blocked||!selected||active(selected)||selected.tool==='validator';
      for(const id of ['#run-role','#run-mode','#run-tool','#run-model','#run-effort','#run-instruction'])q(id).disabled=busy||running||locked;
      q('#run-diff').disabled=busy||!selected||active(selected)||selected.mode!=='worktree'||!selected.workspace;
      q('#run-stop').disabled=busy||!access?.authorized||!active(selected)||selected.status==='stopping';
      document.querySelectorAll('[data-action="edit"],[data-action="archive-task"]').forEach(b=>b.disabled=running||locked);
    }
    function drawLog(){const log=q('#run-log'),follow=log.scrollTop+log.clientHeight>=log.scrollHeight-40;log.textContent=(viewRaw?raw:readable)||(selected&&!active(selected)?'AI 출력이 없습니다. 위의 실행 상태와 오류를 확인하세요.':'출력을 기다리고 있습니다…');if(follow)log.scrollTop=log.scrollHeight;q('#run-log-note').textContent=(raw.length>=limit||readable.length>=limit?'화면에는 최근 출력만 표시합니다. 전체 출력은 DB에 보관됩니다. ':'')+'브라우저를 닫아도 계속 실행됩니다. 실행 컴퓨터의 서버 종료 시 중단됩니다.';}
    function answer(text){if(typeof text!=='string')return '';try{const parsed=JSON.parse(text);if(parsed&&typeof parsed==='object')return JSON.stringify(parsed,null,2);}catch{}return text;}
    function line(text){try{const e=JSON.parse(text);if(e.type==='item.completed'){const i=e.item||{};if(i.type==='agent_message')readable+=answer(i.text)+'\n';else if(i.type==='command_execution')readable+='> '+(i.command||'명령 실행')+'\n'+(i.aggregated_output||'')+'\n';else if(i.type==='command_output')readable+=(i.text||'');else if(i.type==='tool_call')readable+='도구: '+i.name+(i.error?' · '+i.error:'')+'\n';else if(i.type==='file_change')readable+='파일 변경: '+(i.changes||[]).map(c=>c.path).join(', ')+'\n';}else if(e.type==='assistant'){for(const c of e.message?.content||[])if(c.type==='text')readable+=answer(c.text)+'\n';else if(c.type==='tool_use')readable+='도구: '+c.name+'\n';}else if(e.type==='result'){if(!readable.trim()&&e.result)readable+=answer(e.result)+'\n';if(e.is_error)readable+=(e.errors||['AI 실행 오류']).join('\n')+'\n';}else if(e.type==='turn.failed'||e.type==='error')readable+=(e.error?.message||e.message||'AI 실행 오류')+'\n';}catch{readable+=text+'\n';}readable=readable.slice(-limit);}
    function ingest(events,terminal){for(const e of events){raw=(raw+e.text).slice(-limit);if(e.channel!=='stdout'){readable=(readable+e.text).slice(-limit);continue;}pending+=e.text;let index;while((index=pending.indexOf('\n'))>=0){line(pending.slice(0,index));pending=pending.slice(index+1);}if(pending.length>limit){readable=(readable+pending).slice(-limit);pending='';}}if(terminal&&pending){line(pending);pending='';}drawLog();}
    function status(){if(!selected)return;drawRequest();runs=runs.map(r=>r.id===selected.id?selected:r);const badge=document.querySelector('#task-status');if(badge&&runs.length&&host.dataset.flowLocked!=='true'&&!badge.classList.contains('done')){const top=runs.find(active)||runs[0];badge.textContent=top.status==='succeeded'?'AI 응답 완료 · 미반영':labels[top.status];badge.className='tag '+(active(top)?'running':['failed','interrupted'].includes(top.status)?'attention':'');}q('#run-status').textContent=selected.failure_kind==='quota'?'사용 한도 도달 · 담당 변경 가능':selected.failure_kind==='rate_limit'?'호출 제한 · 잠시 뒤 재시도 또는 담당 변경':labels[selected.status]||selected.status;q('#run-info').textContent=roles[selected.role]+' · '+toolName[selected.tool]+' · '+(selected.tool==='validator'?'검증 명령':modelName(selected))+' · '+(selected.mode==='worktree'?'별도 작업본':'읽기 전용')+(selected.workspace?'\n작업 폴더: '+selected.workspace:'')+(selected.error?'\n'+selected.error:'');controls();}
    function choose(id){q('#run-patch').hidden=true;selected=runs.find(r=>r.id===id)||null;cursor=0;pending=raw=readable='';requestId=null;if(selected){status();drawLog();}controls();}
    async function tick(){
      if(polling||!alive())return;
      clearTimeout(timer);polling=true;let delay=5000;
      try{
        const list=await api('execution/runs?task='+task.id);if(!alive())return;runs=list.runs;WorkspaceStage.update('runs',runs);drawRuns();if(followLatest&&runs.length&&selected?.id!==runs[0].id)choose(runs[0].id);
        const picker=q('#run-history');picker.innerHTML=runs.length?runs.map(r=>'<option value="'+r.id+'">'+esc(roles[r.role]+' · '+labels[r.status]+' · '+new Date(r.created_at).toLocaleString())+'</option>').join(''):'<option value="">실행 기록 없음</option>';
        if(!selected&&runs.length)choose(runs[0].id);
        if(selected){picker.value=selected.id;const id=selected.id,after=cursor;const data=await api('execution/output/'+id+'?after='+after);if(!alive()||selected?.id!==id||cursor!==after)return;selected=data.run;cursor=data.cursor;ingest(data.events,!active(selected)&&!data.more);status();if(data.more)delay=100;else if(active(selected))delay=1200;}
        controls();
      }catch(e){if(alive()){message(e.message);WorkspaceStage.error('runs');}}
      finally{polling=false;if(alive())timer=setTimeout(tick,delay);}
    }
    q('#run-role').onchange=()=>{requestId=null;assignment();};
    q('#run-tool').onchange=()=>{requestId=null;const first=catalog.tools[q('#run-tool').value]?.models[0];q('#run-model').innerHTML='';q('#run-model').add(new Option(first?.label||'모델 선택',first?.value||''));assignment(false);};
    q('#run-model').onchange=()=>{requestId=null;efforts();};
    q('#run-effort').onchange=()=>{requestId=null;};
    q('#run-mode').onchange=()=>{requestId=null;};
    q('#run-history').onchange=()=>{followLatest=false;followLabel();choose(q('#run-history').value);tick();};
    q('#run-diff').onclick=async()=>{if(!selected)return;const id=selected.id;q('#run-diff').disabled=true;try{const value=await api('execution/diff/'+id);if(!alive()||selected?.id!==id)return;q('#run-patch').textContent=value.patch||'변경 없음';q('#run-patch').hidden=false;}catch(e){if(alive())message(e.message);}finally{if(alive())controls();}};
    q('#run-view').onclick=()=>{viewRaw=!viewRaw;q('#run-view').textContent=viewRaw?'읽기 편한 출력 보기':'원본 출력 보기';drawLog();};
    function followLabel(){q('#run-follow').textContent=followLatest?'최신 실행 따라가는 중':'최신 실행 따라가기';q('#run-follow').setAttribute('aria-pressed',String(followLatest));}
    q('#run-follow').onclick=()=>{followLatest=!followLatest;followLabel();tick();};
    q('#run-instruction').oninput=()=>{requestId=null;};
    q('#run-instruction').addEventListener('paste',e=>{
      const files=[...e.clipboardData.files].filter(f=>f.type.startsWith('image/')),text=e.clipboardData.getData('text/plain');
      // Office apps add a picture of the copied text: the text is what was meant. A file copied in Finder brings only its name.
      if(!files.length||text&&!files.some(f=>text.includes(f.name)))return;
      e.preventDefault();
      if(locationLabel!=='Main'){message('원격 컴퓨터의 작업에는 아직 이미지를 보낼 수 없습니다.');return;}
      attach(files);
    });
    async function startRun(continuing,question=false){if(busy)return;message();if(images.length&&selectedAssignment().tool==='ollama'){message('이미지는 Claude Code나 Codex에 보낼 수 있습니다. 실행 AI를 바꾸거나 이미지를 빼세요.');return;}busy=true;controls();const sending=images,instruction=q('#run-instruction').value.trim();if(question&&!instruction){message('질문을 입력하세요.');busy=false;controls();return;}const data={role:question?'plan':q('#run-role').value,revision:task.revision,mode:question?'read-only':continuing?selected.mode:q('#run-mode').value,assignment:selectedAssignment(),...(continuing?{parent:selected.id}:{}),...(instruction?{instruction:question?'질문에 답하고 설계만 설명하세요. 파일을 수정하지 마세요.\n'+instruction:instruction}:{})};try{for(const image of sending)image.name=image.name||(await api('execution/attachment','POST',{task_id:task.id,data:await encoded(image.file)})).name;if(!alive())return;if(sending.length)data.attachments=[...new Set(sending.map(image=>image.name))];const fingerprint=JSON.stringify(data);if(fingerprint!==requestFingerprint){requestId=null;requestFingerprint=fingerprint;}requestId=requestId||crypto.randomUUID().replaceAll('-','');const run=await api('execution/start/'+task.id,'POST',{id:requestId,...data});if(!alive())return;runs.unshift(run);followLatest=true;followLabel();q('#run-instruction').value='';images=[];drawImages();choose(run.id);await tick();}catch(e){if(alive()){message(e.message);WorkspaceStage.error('runs');}}finally{busy=false;if(alive())controls();}};
    q('#run-question').onclick=()=>startRun(false,true);
    host.addEventListener('select-run',e=>{followLatest=false;followLabel();choose(e.detail);tick();});
    host.addEventListener('select-role',e=>{const run=runs.find(r=>r.role===e.detail);if(run){followLatest=false;followLabel();choose(run.id);tick();}if(!q('#run-role').disabled){q('#run-role').value=e.detail;assignment();}});
    q('#run-start').onclick=()=>startRun(false);
    q('#run-continue').onclick=()=>startRun(true);
    host.addEventListener('flow-state',controls);
    q('#run-stop').onclick=async()=>{if(busy||!selected)return;busy=true;controls();message();try{const run=await api('execution/stop/'+selected.id,'POST',{});if(!alive())return;selected=run;status();await tick();}catch(e){if(alive()){message(e.message);WorkspaceStage.error('runs');}}finally{busy=false;if(alive())controls();}};
    try{access=await api('execution/access');if(!alive())return;q('#execution-access').textContent=!access.available?'실행 관리자가 연결되지 않았습니다. 서버를 업데이트·재시작하세요.':access.authorized?'이 브라우저에서 AI 실행을 시작·중단할 수 있습니다.':'실행 권한 연결: bin 폴더에서 ./kanban open으로 이 브라우저를 여세요. 기록은 계속 확인할 수 있습니다.';assignment();await tick();}catch(e){if(alive()){message(e.message);WorkspaceStage.error('runs');}}
  }
  return {reset,mount,consumeAccess};
})();

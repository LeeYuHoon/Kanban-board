'use strict';
const WorkspaceTerminal=(()=>{
 async function mount({api,esc,task}){
  const host=document.querySelector('#terminal-panel');if(!host||!task)return;
  let owner=sessionStorage.getItem('workspace-terminal-owner');if(!owner){owner=crypto.randomUUID().replaceAll('-','');sessionStorage.setItem('workspace-terminal-owner',owner);}
  let id=null,cursor=0,owned=false,lastHeartbeat=0;
  host.innerHTML='<div class="row between"><h2>수동 터미널</h2><span class="tag" id="terminal-mode">터미널 닫힘</span></div><p class="hint">기록 조회와 입력은 별개입니다. 출력은 실행 권한이 있는 브라우저에서 볼 수 있고, 명령은 입력 권한을 받은 탭 하나만 보낼 수 있습니다.</p><p>최근 작업본에서 셸을 엽니다. 작업본이 아직 없으면 프로젝트 원본 폴더를 사용합니다. 수동 터미널이 열려 있는 동안 이 작업의 AI 실행은 대기합니다. 최근 출력만 보관합니다.</p><p role="status"></p><div class="actions"><button id="terminal-open">터미널 열기·재연결</button><button id="terminal-claim" disabled>입력 권한 받기</button><button id="terminal-release" disabled>입력 권한 내려놓기</button><button id="terminal-close" disabled>터미널 종료</button></div><pre id="terminal-output" tabindex="0" aria-label="터미널 출력"></pre><form id="terminal-input"><label>셸에 보낼 명령<textarea name="command" rows="2" maxlength="8000" placeholder="명령을 입력하세요" disabled></textarea></label><div class="actions"><button type="submit" disabled>명령 전송</button><button type="button" id="terminal-interrupt" disabled>Ctrl+C</button></div></form>';
  const q=s=>host.querySelector(s),message=text=>{if(host.isConnected)q('[role="status"]').textContent=text;};
  function mode(running){const tag=q('#terminal-mode');if(!tag)return;tag.textContent=!running?'터미널 닫힘 · 기록만 표시':owned?'입력 권한: 이 탭':'기록 조회 전용 · 입력 권한 없음';tag.className='tag '+(running&&owned?'running':'');}
  function controls(running){q('#terminal-claim').disabled=!running;q('#terminal-release').disabled=!running||!owned;q('#terminal-close').disabled=!running||!owned;q('textarea').disabled=!running||!owned;q('button[type=submit]').disabled=!running||!owned;q('#terminal-interrupt').disabled=!running||!owned;}
  function display(value){
   if(!host.isConnected)return;
   const output=q('#terminal-output');for(const event of value.events){output.textContent+=event.text.replace(/\x1b\[[0-?]*[ -/]*[@-~]/g,'').replace(/\x1b\][^\x07]*(?:\x07)/g,'');}output.textContent=output.textContent.slice(-200000);cursor=value.cursor;output.scrollTop=output.scrollHeight;
   controls(value.status==='running');mode(value.status==='running');message(value.directory+' · '+(value.status==='running'?'실행 중':'종료됨'));
  }
  async function poll(){
   if(!host.isConnected||!id)return;
   try{const value=await api('execution/terminal-output/'+id+'?after='+cursor);if(!host.isConnected)return;display(value);if(value.status!=='running')return;if(owned&&Date.now()-lastHeartbeat>10000){try{await api('execution/terminal-claim','POST',{id,owner});lastHeartbeat=Date.now();}catch{owned=false;controls(true);mode(true);}}}
   catch(error){message(error.message);}
   if(host.isConnected)setTimeout(poll,1000);
  }
  q('#terminal-open').addEventListener('click',async e=>{e.target.disabled=true;try{const value=await api('execution/terminal-start','POST',{task_id:task.id,owner});const was=id;id=value.id;cursor=0;q('#terminal-output').textContent='';try{await api('execution/terminal-claim','POST',{id,owner});owned=true;}catch{owned=false;}display(value);if(was!==id)poll();}catch(error){message(error.message);}finally{if(e.target.isConnected)e.target.disabled=false;}});
  q('#terminal-claim').addEventListener('click',async()=>{try{await api('execution/terminal-claim','POST',{id,owner});owned=true;controls(true);mode(true);message('이 탭이 입력 권한을 받았습니다.');}catch(error){message(error.message);}});
  q('#terminal-release').addEventListener('click',async()=>{try{await api('execution/terminal-release','POST',{id,owner});owned=false;controls(true);mode(true);message('입력 권한을 내려놓았습니다. 기록은 계속 볼 수 있습니다.');}catch(error){message(error.message);}});
  q('#terminal-close').addEventListener('click',async()=>{try{await api('execution/terminal-close','POST',{id,owner});owned=false;controls(false);mode(false);}catch(error){message(error.message);}});
  q('#terminal-input').addEventListener('submit',async e=>{e.preventDefault();const input=q('textarea');if(!owned||!input.value.trim())return;try{await api('execution/terminal-input','POST',{id,owner,text:input.value+'\n'});input.value='';}catch(error){message(error.message);}});
  q('#terminal-interrupt').addEventListener('click',async()=>{try{await api('execution/terminal-input','POST',{id,owner,text:'\u0003'});}catch(error){message(error.message);}});
  try{const {terminals}=await api('execution/terminals?task='+task.id);if(!host.isConnected)return;const active=terminals.find(t=>t.status==='running');if(active){id=active.id;await poll();}}catch(error){message(error.message);}
 }
 return {mount};
})();

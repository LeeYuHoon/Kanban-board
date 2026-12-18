/* Explicit user actions; polling only reads durable workflow state. */
'use strict';
const WorkspaceAutomation=(()=>{
 const stages={preparation:'AI 작업 준비',plan:'설계',code:'구현',validate:'검증 명령',browser:'브라우저 확인',test:'AI 테스트',review:'검수'};
 function runningPreparation(state){return ['running','waiting_capacity','dispatching'].includes(state?.status);}
 function preparationTools(selection,report,esc){
  const status={selected:'사용 예정',required_unavailable:'필수 도구 준비 필요',builtin_fallback:'기본 기능으로 대체',pending:'실행 전',assigned:'실행에 배정',instructions_delivered:'지침 전달 확인',connected_for_run:'실행 전달 · 호출 미확인',call_observed:'호출 기록 확인'};
  const decisions=selection?.decisions||[];
  return '<section class="preparation-tools"><h4>사용할 도구</h4><p class="hint">설치·호환성·권한·대표 과제 검증을 통과한 도구만 자동 배정합니다. 새 설치나 권한 확대는 하지 않습니다.</p>'+(selection?.manual_preserved?'<p>사용자가 저장한 도구 구성은 유지했습니다.</p>':'')+(decisions.length?'<div class="preparation-roles">'+decisions.map(item=>'<article class="preparation-role"><h4>'+esc(item.selection?item.selection.name+' · '+item.selection.version:item.capability)+'</h4><p>'+esc(stages[item.role])+' · '+esc(item.role_ids?.length?'지정 직군 적용':'단계 공통')+' · '+esc(item.selection?.kind||'기본 도구')+'</p><p>'+esc(item.reason)+'</p>'+(item.availability_reason?'<p class="hint">'+esc(item.availability_reason)+'</p>':'')+'<p><b>'+esc(status[item.status])+'</b></p><p class="hint">'+esc(item.permissions?.join(', ')||(item.required?'도구함에서 필요한 도구·연결·검증 상태를 확인한 뒤 재개하세요.':'기본 파일 읽기·편집·검증 명령을 사용합니다.'))+'</p></article>').join('')+'</div>':(selection?.manual_preserved?'<p>기존 설정 이외에 AI가 추가로 선정한 도구가 없습니다.</p>':'<p>추가 도구 없이 기본 파일 읽기·편집·검증 기능으로 진행합니다.</p>'))+'<h4>단계 실행 기록</h4>'+(report.length?'<ul>'+report.map(item=>'<li>'+esc(stages[item.role]+' · '+item.name+' '+item.version+' — '+status[item.status])+'</li>').join('')+'</ul>':'<p class="hint">추가 도구에 대한 실행 기록이 없습니다.</p>')+'<p class="hint">지침 전달은 해당 지침을 준수했다는 판정이 아닙니다. MCP 호출 기록은 호출 성공이나 결과 품질과 별도로 표시합니다.</p></section>';
 }
 function toolBelongs(item,role){return item.role_ids?.length?item.role_ids.includes(role.id):role.stages.includes(item.role);}
 function toolReportBelongs(item,role,brief){
  const choices=(brief.tool_selection?.decisions||[]).filter(choice=>choice.role===item.role&&choice.selection?.release_id===item.release_id);
  return choices.length?choices.some(choice=>toolBelongs(choice,role)):role.stages.includes(item.role);
 }
 function remainingPreparationTools(brief,report,esc){
  
  const decisions=(brief.tool_selection?.decisions||[]).filter(item=>!brief.roles.some(role=>toolBelongs(item,role))),remaining=report.filter(item=>!brief.roles.some(role=>toolReportBelongs(item,role,brief)));
  return decisions.length||remaining.length?'<details><summary>기타 단계 도구</summary>'+preparationTools({...brief.tool_selection,decisions},remaining,esc)+'</details>':'';
 }
 function preparationView(brief,esc,report=[]){
  const list=items=>items.map(value=>'<li>'+esc(value)+'</li>').join('');
  return '<details class="preparation-summary" open><summary>AI 작업 준비 · 구성 근거 보기</summary><p>'+esc(brief.objective)+'</p><p class="hint">설계 AI가 PM 조율을 겸임합니다. 전문 역할은 기존 단계별 AI에 배정되며, 역할 수만큼 실행을 늘리지 않습니다.</p><div class="preparation-roles">'+brief.roles.map(role=>'<article class="preparation-role"><h3>'+esc(role.name)+'</h3><dl>'+[['선정 이유',role.reason],['목표',role.goal],['담당 범위',role.scope],['결과물',role.deliverable],['완료 조건',role.acceptance],['참여 단계',role.stages.map(s=>stages[s]).join(' → ')],['선행 역할',role.depends_on.map(id=>brief.roles.find(r=>r.id===id)?.name||id).join(', ')||'없음']].map(([label,value])=>'<dt>'+label+'</dt><dd>'+esc(value)+'</dd>').join('')+'</dl>'+preparationTools({...brief.tool_selection,decisions:(brief.tool_selection?.decisions||[]).filter(item=>toolBelongs(item,role))},report.filter(item=>toolReportBelongs(item,role,brief)),esc)+'<div class="preparation-owner">'+esc(role.assignment.tool+' · '+(role.assignment.model||'기본 모델'))+'</div></article>').join('')+'</div>'+remainingPreparationTools(brief,report,esc)+'<h3>프로젝트 확인 근거</h3><ul>'+list(brief.evidence)+'</ul>'+(brief.questions.length?'<h3>AI가 확인을 요청한 질문</h3><ul>'+list(brief.questions)+'</ul>':'')+(brief.excluded.length?'<h3>별도로 배정하지 않는 역할</h3><ul>'+list(brief.excluded)+'</ul>':'')+'</details>';
 }
 // Decision questions the preparation raised: options, a free answer, and what was saved last.
 function questionsView(asked,state,waiting,authorized,closed,task,esc){
  const given=state.answers?.items||[];
  const option=(i,value)=>'<label class="check"><input type="radio" name="q'+i+'" value="'+esc(value)+'"'+(given[i]?.choice===value?' checked':'')+'><span>'+esc(value==='보류'?'보류 — 이 질문에 의존하는 부분만 미확정으로 두고 진행':value)+'</span></label>';
  const card=(item,i)=>'<fieldset class="flow-question"><legend>'+(i+1)+'. '+esc(item.question)+'</legend>'+(item.reason?'<p class="hint">'+esc(item.reason)+'</p>':'')+[...item.options,'보류'].map(value=>option(i,value)).join('')+'<textarea name="d'+i+'" maxlength="2000" aria-label="'+(i+1)+'번 질문 상세 답변" placeholder="직접 입력하거나 선택한 답에 조건을 덧붙이세요.">'+esc(given[i]?.detail||'')+'</textarea></fieldset>';
  return '<h3>결정 질문 '+asked.length+'개</h3><p class="hint">AI가 설계 전에 확인을 요청한 질문입니다. 답은 설계·구현·검수 담당에게 그대로 전달됩니다. 미응답과 보류는 승인으로 처리하지 않습니다.'+(state.answers?' 마지막 저장: '+esc(new Date(state.answers.answered_at).toLocaleString('ko-KR')):'')+'</p><form id="flow-questions-form">'+asked.map(card).join('')+'<label>추가 지시 (선택)<textarea name="extra" maxlength="4000" placeholder="함께 반영할 조건이 있으면 적어 주세요.">'+esc(state.answers?.extra||'')+'</textarea></label>'+'<p class="form-error" id="flow-questions-error" role="alert"></p><div class="actions"><a class="button" href="/api/execution/task-questions-html?id='+encodeURIComponent(task.id)+'" target="_blank" rel="noopener">질문을 HTML로 보기</a>'+(closed?'':'<button type="button" id="flow-answers-save"'+(authorized?'':' disabled')+'>답변 저장</button>')+(waiting?'<button type="submit" class="primary"'+(authorized?'':' disabled')+'>답변을 전달하고 설계 시작</button>':'')+'</div></form>';
 }
 const verdictName=r=>({pass:'통과',fail:'문제 발견',unverified:'결함 없음 · 확인 못 한 항목 있음'})[r.verdict||(r.approved?'pass':'fail')];
 const severities={critical:'매우 높음',high:'높음',medium:'중간',low:'낮음'};
 // Findings that did not send the code back. Choosing some only fills in the revision request; nothing is sent yet.
 const keptNotes=state=>(state?.notes||[]).filter(n=>n.digest===state.verified_digest);
 const noteHead=(n,esc)=>'<b>'+esc(n.title)+'</b> <small>'+esc('중요도 '+(severities[n.severity]||n.severity)+' · '+n.file+(n.accepted?' · 그대로 두기로 결정함':''))+'</small>';
 const noteBody=(n,esc)=>'<details><summary>근거와 재현 방법</summary><p class="feedback-text">'+esc(n.evidence)+'</p>'+(n.reproduction?'<p class="feedback-text">재현: '+esc(n.reproduction)+'</p>':'')+'</details>';
 // The automatic corrections ended on the AI's judgement: the user may leave what is left as it is.
 function rejectedView(pending,authorized,esc){
  const {findings,summary}=pending.result,serious=findings.some(f=>['critical','high'].includes(f.severity)),next=pending.stage==='test'?'검수 담당이 이어서 검토합니다.':'변경 확인으로 넘어갑니다.';
  return '<h3>남은 AI 지적'+(findings.length?' '+findings.length+'건':'')+'</h3><p class="hint">'+(pending.stage==='test'?'테스트':'검수')+' 담당 AI가 아래 문제를 이유로 통과시키지 않았고, 자동 수정은 멈췄습니다. 검증 명령은 실패하지 않았습니다. 고치려면 아래에서 담당을 골라 재개하고, 그대로 둬도 괜찮으면 이대로 진행하세요.</p><p class="feedback-text section-gap">'+esc(summary)+'</p><form id="flow-rejected-form">'+findings.map(f=>'<div class="flow-question"><div>'+noteHead(f,esc)+'</div>'+noteBody(f,esc)+'</div>').join('')+(serious?'<p class="form-error">중요도가 높은 지적이 있습니다. 데이터 손실이나 보안 문제일 수 있으니 근거를 먼저 확인하세요.</p>':'')+'<div><label class="check browser-check"><input type="checkbox" name="ack" required><span>남은 지적을 확인했고, 고치지 않고 그대로 두겠습니다.</span></label></div><p class="hint">이대로 진행하면 '+next+' 지적은 작업 보고서에 남고, 원본은 변경 확인에서 반영을 눌러야 바뀝니다.</p><p class="form-error" id="flow-rejected-error" role="alert"></p><div class="actions"><button type="submit"'+(authorized?'':' disabled')+'>이대로 진행</button></div></form>';
 }
 function notesView(notes,open,esc){
  return '<h3>고치지 않고 남긴 AI 지적 '+notes.length+'건</h3><p class="hint">다시 구현할 만큼 중요하지 않다고 AI가 판단했거나, 그대로 두기로 직접 결정한 지적입니다. '+(open?'고치고 싶은 것만 고르세요. 그대로 두려면 고르지 않아도 됩니다.':'변경 확인 단계에서 고칠지 고를 수 있습니다.')+'</p><form id="flow-notes-form">'+notes.map((n,i)=>{const head=noteHead(n,esc);
   return '<div class="flow-question">'+(open?'<label class="check"><input type="checkbox" name="note" value="'+i+'"><span>'+head+'</span></label>':'<div>'+head+'</div>')+noteBody(n,esc)+'</div>';}).join('')+(open?'<div class="actions"><button type="submit" disabled>고른 지적을 수정 요청에 넣기</button></div>':'')+'</form>';
 }
 // The items the AI could not verify, with the user's own result for each. Nothing is preselected.
 function checkView(pending,authorized,esc){
  const items=pending.result.unverified,option=(i,value,label)=>'<label class="check"><input type="radio" required name="c'+i+'" value="'+value+'"><span>'+label+'</span></label>';
  const findings=pending.result.findings||[];
  return '<h3>직접 확인할 항목 '+items.length+'개</h3><p class="hint">'+(pending.stage==='test'?'테스트':'검수')+(pending.result.accepted_by_user?' 담당 AI가 지적과 별개로 아래 항목은 확인하지 못했습니다.':' 담당 AI는 결함을 찾지 못했지만 아래 항목은 확인할 수 없었습니다.')+' 구현을 다시 실행하지 않고 기다리고 있습니다.</p><details><summary>AI 판단 근거'+(findings.length?' · 참고 지적 '+findings.length+'건':'')+'</summary><p class="feedback-text">'+esc(pending.result.summary)+'</p>'+findings.map(f=>'<p class="feedback-text">'+esc(f.severity+' · '+f.title+' · '+f.file+'\n'+f.evidence)+'</p>').join('')+'</details><form id="flow-check-form">'+items.map((item,i)=>'<fieldset class="flow-question"><legend>'+(i+1)+'. '+esc(item.item)+'</legend>'+(item.reason?'<p class="hint">확인하지 못한 이유: '+esc(item.reason)+'</p>':'')+(item.how?'<p class="hint">확인 방법: '+esc(item.how)+'</p>':'')+option(i,'ok','확인했고 이상 없습니다')+option(i,'problem','문제가 있습니다')+'<textarea name="n'+i+'" maxlength="2000" aria-label="'+(i+1)+'번 항목 메모" placeholder="문제가 있으면 무엇이 잘못됐는지 적어 주세요."></textarea></fieldset>').join('')+'<p class="hint">모두 이상 없으면 다음 단계로 넘어갑니다. 문제가 하나라도 있으면 메모를 구현 담당에게 전달하고 다시 검증합니다. 원본은 바뀌지 않습니다.</p><p class="form-error" id="flow-check-error" role="alert"></p><div class="actions"><button type="submit" class="primary"'+(authorized?'':' disabled')+'>확인 결과 보내기</button></div></form>';
 }
 const VIEW={desktop:'데스크톱 1440px',mobile:'모바일 390px'};
 const browserFields=(value,esc)=>'<div class="browser-fields" '+(value?'':'hidden')+'><label>확인할 주소 (선택, 한 줄에 하나, 최대 5개)<textarea name="browser-paths" spellcheck="false" placeholder="/index.html">'+esc((value?.paths||[]).join('\n'))+'</textarea></label><label>서버 명령 (선택, 인수 배열)<input name="browser-command" spellcheck="false" value="'+esc(value?.command?JSON.stringify(value.command):'')+'" placeholder="[&quot;python3&quot;,&quot;app.py&quot;,&quot;--port&quot;,&quot;{port}&quot;]"></label><label class="check browser-check"><input type="checkbox" name="browser-clicks"'+(value?.clicks===false?'':' checked')+'><span>눌러 보고 입력해 보기 — 버튼·탭·선택 칸을 마우스와 키보드로 조작하고, 입력 칸에 예시 값과 경계값을 적어 보냅니다. 오류, 바뀐 내용, 복사된 내용, 초점 표시를 기록합니다.</span></label><p class="hint">주소를 비우면 이번에 변경한 HTML 파일을 엽니다. 서버가 필요한 앱은 명령을 입력하세요. {port}와 PORT 환경 변수에 사용할 포트를 넣어 주며, 작업본의 사본에서 실행합니다.</p></div>';
 const browserOption=(value,esc,id='')=>'<label class="check browser-check"><input type="checkbox" name="browser-on"'+(id?' id="'+id+'"':'')+(value?' checked':'')+'><span>브라우저 확인 — 검증 명령 뒤에 실제 Chrome으로 열어 스크립트 오류·휴대폰 폭·화면 캡처를 확인합니다. 외부 인터넷은 차단합니다.</span></label>'+browserFields(value,esc);
 function bindBrowser(root){const on=root.querySelector('[name=browser-on]');if(on)on.onchange=()=>{root.querySelector('.browser-fields').hidden=!on.checked;};}
 function readBrowser(root){
  if(!root.querySelector('[name=browser-on]')?.checked)return null;
  const raw=root.querySelector('[name=browser-command]').value.trim();let command=null;
  if(raw)try{command=JSON.parse(raw);}catch{throw new Error('서버 명령은 ["python3","app.py","{port}"] 같은 문자열 배열로 입력하세요.');}
  return {paths:root.querySelector('[name=browser-paths]').value.split('\n').map(s=>s.trim()).filter(Boolean),command,...(root.querySelector('[name=browser-clicks]').checked?{}:{clicks:false})};
 }
 // What each press did, in the order it was made.
 function clicksView(p,report,state,esc){
  if(!p.clicks)return '';
  if(!p.clicks.length)return '<p class="hint">누를 수 있는 버튼이나 탭을 찾지 못했습니다.</p>';
  return '<details class="browser-clicks"><summary>눌러 본 결과 '+p.clicks.length+'개'+(p.clicks_left?' · 누르지 않음 '+p.clicks_left+'개':'')+'</summary><ol>'+p.clicks.map(c=>'<li>'+(c.fresh?'<small>새로 연 화면</small> ':'')+'<b>'+esc(c.label)+'</b><br>'+esc(c.result)+(c.screenshot&&!state.device_id?' <a href="/api/execution/browser-shot?run='+encodeURIComponent(report.run_id)+'&name='+encodeURIComponent(c.screenshot)+'" target="_blank" rel="noopener" aria-label="'+esc(c.label)+' 누른 뒤 캡처 보기">캡처 보기</a>':'')+'</li>').join('')+'</ol></details>';
 }
 // Where Tab went, whether the focus could be seen, and what each key did.
 const stopKind={button:'버튼',tab:'탭',check:'선택 칸',select:'목록',fold:'접기',link:'링크',field:'입력란',frame:'안쪽 페이지',other:'요소'};
 function keyboardView(p,esc){
  const k=p.keyboard,m=p.motion;let out='';
  if(k&&!k.stops.length)out+='<p class="hint">Tab으로 갈 수 있는 요소가 없습니다.</p>';
  if(k?.stops.length){const plain=k.stops.filter(s=>s.focus===false).length,unknown=k.stops.filter(s=>s.focus===null).length;
   out+='<details class="browser-keys"><summary>키보드 확인 · Tab '+k.stops.length+'곳 · '+(plain?'초점 안 보임 '+plain+'곳':unknown?'초점 표시 판단 못 함 '+unknown+'곳':'초점 모두 보임')+'</summary><ol>'+k.stops.map(s=>'<li><b>'+esc(s.label)+'</b> <small>'+esc(stopKind[s.kind]||'')+(s.focus===false?' · 초점이 보이지 않음':s.focus===null?' · 초점 표시 판단 못 함':'')+'</small></li>').join('')+'</ol>'+(k.more?'<p class="hint">끝까지 따라가지 못했습니다.</p>':k.back===false?'<p class="hint">Shift+Tab의 순서가 다릅니다.</p>':'')+(k.actions.length?'<ul>'+k.actions.map(a=>'<li><b>'+esc(a.label)+'</b> <small>'+esc(a.key)+'</small><br>'+esc(a.result)+'</li>').join('')+'</ul>':'')+(k.actions_left?'<p class="hint">키를 눌러 보지 않은 요소 '+k.actions_left+'개</p>':'')+(k.views?.length?'<p><b>누른 뒤의 Tab 순서</b></p><ul>'+k.views.map(v=>'<li><b>'+esc(v.label)+'</b>'+(v.focus?' <small>초점이 '+esc(v.focus)+'(으)로 옮겨 감</small>':v.lost?' <small>초점이 어느 요소에도 남지 않음</small>':'')+'<br>'+esc(v.order.join(' → ')||'더 갈 곳 없음')+(v.more?' …':'')+(v.gone.length?'<br><small>이제 Tab으로 가지 않음: '+esc(v.gone.slice(0,6).join(', '))+(v.gone.length>6?' 외 '+(v.gone.length-6)+'개':'')+'</small>':'')+(v.restored===false?'<br><small>되돌려도 처음과 다릅니다.</small>':'')+'</li>').join('')+'</ul>':'')+'</details>';}
  if(m)out+='<p class="hint">움직임 줄이기: '+(m.reduced?'켜도 '+m.reduced+'개가 움직입니다.':m.normal?'켜면 움직임이 모두 멈춥니다.':'처음부터 움직이는 요소가 없습니다.')+'</p>';
  return out;
 }
 // What was typed, what the page answered, and which unusual values it let through.
 const typedValue=v=>v&&!v.trim()?'공백만':v;
 function typingView(p,report,state,esc){
  const t=p.typing;if(!t?.forms.length)return '';
  const tag=x=>x.verdict==='accepted'?'받음':x.verdict==='refused'?'막음: '+x.text:x.text;
  return t.forms.map(f=>'<details class="browser-typing"><summary>입력 확인 · '+(f.way?esc(f.way)+' 나타난 ':'')+'칸 '+f.fields.length+'개 · '+(f.stuck?'예시 값이 받아들여지지 않음':'예시 값으로 보냄')+'</summary><ul>'+f.fields.map(x=>'<li><b>'+esc(x.label)+'</b> <small>'+esc(x.typed||'')+(x.held!==x.typed?' → '+esc(x.held||'빈칸'):'')+'</small>'+(x.middle&&!x.middle.after?'<br>중간을 고치면 커서가 다른 자리로 튑니다.':'')+'</li>').join('')+'</ul><p><b>보낸 결과</b><br>'+esc(f.result)+'</p>'+(f.back?'<p class="hint">'+esc(f.back.label)+' → 적은 값 '+(f.back.kept?'모두 유지':'일부 또는 전부 달라짐')+'</p>':'')+(f.probes.length?'<ul>'+f.probes.map(x=>'<li><b>'+esc(x.label)+'</b>'+x.tries.map(y=>'<br><small>'+esc(typedValue(y.value))+'</small> '+esc(tag(y))).join('')+'</li>').join('')+'</ul>':'')+(f.left||f.skipped?'<p class="hint">시험하지 않은 값 '+f.left+'개 · 적지 않은 칸 '+f.skipped+'개</p>':'')+(state.device_id?'':f.shots.map(s=>'<a href="/api/execution/browser-shot?run='+encodeURIComponent(report.run_id)+'&name='+encodeURIComponent(s.name)+'" target="_blank" rel="noopener">'+esc(s.what)+' 캡처 보기</a>').join(' · '))+'</details>').join('')+(t.left?'<p class="hint">적지 않은 칸 '+t.left+'개</p>':'');
 }
 function imeView(p,esc){
  const ime=p?.ime;
  if(!ime)return '';
  const labels={
   observed:'관찰 결과',interrupted:'중단(입력 대상 변경)',
   no_target:'미실행(적합한 빈 칸 없음)',budget:'미실행(시간 부족)',skipped:'미실행(기존 검사 문제)',
   timeout:'확인 미완료(시간 초과)',error:'확인 미완료(실행 오류)'
  };
  const {status}=ime;
  if(typeof status!=='string'||!Object.hasOwn(labels,status))return '';
  const evidence=[];
  if(status==='observed'||status==='interrupted'){
   const events={compositionstart:'시작',compositionupdate:'갱신',compositionend:'끝',composingInputs:'조합 중 입력'};
   for(const [key,label] of Object.entries(events)){
    const count=ime[key];
    if(Number.isSafeInteger(count)&&count>=0)evidence.push(label+' '+count+'회');
   }
   const match=value=>value===true?'일치':value===false?'불일치':'확인 불가';
   if(Array.isArray(ime.steps)&&ime.steps.length)evidence.push('단계별 값 '+ime.steps.map(match).join(' → '));
   if(status==='observed')evidence.push('확정값 '+match(ime.committed));
  }
  return '<details class="browser-typing"><summary>한글 조합 · '+esc(labels[status])+'</summary><p class="hint">CDP 모의 시험 · 실제 OS 키보드 제외</p>'+(evidence.length?'<p>'+esc(evidence.join(' · '))+'</p>':'')+'</details>';
 }
 // Where the links to other pages led, and whether the page there leads back.
 function linksView(p,esc){
  const l=p.links;if(!l||!l.items.length&&!l.outside.length)return '';
  const bad=l.items.filter(x=>x.status).length;
  const did=x=>x.status?esc(x.to)+' 열리지 않음 (HTTP '+x.status+')':x.window?'새 창으로 열림: '+esc(x.url):!x.to?'화면이 옮겨 가지 않음':esc(x.to)+' 열림'+(x.title?' <small>'+esc(x.title)+'</small>':'')+(x.enter===false?'<br><small>Enter로는 같은 곳으로 가지 않습니다.</small>':'')+(x.back?'<br><small>'+esc(x.back.label)+' → '+(x.back.ok?'돌아옴':'돌아오지 못함')+'</small>':'');
  return '<details class="browser-links"><summary>링크 확인 · '+l.items.length+'개'+(bad?' · 열리지 않음 '+bad+'개':'')+'</summary><ul>'+l.items.map(x=>'<li>'+(x.way?'<small>'+esc(x.way)+'</small> ':'')+'<b>'+esc(x.label)+'</b><br>'+did(x)+'</li>').join('')+'</ul>'+(l.outside.length?'<p class="hint">프로젝트 밖의 주소라 누르지 않음: '+esc(l.outside.join(', '))+'</p>':'')+(l.left?'<p class="hint">눌러 보지 않은 링크 '+l.left+'개</p>':'')+'</details>';
 }
 function browserView(state,esc){
  const report=state?.browser;
  if(!report)return '<p class="hint">'+(state?.browser_check?'아직 브라우저에서 확인하지 않았습니다.':'이 진행은 브라우저 확인을 사용하지 않습니다.')+'</p>';
  if(report.skipped)return '<p class="hint">'+esc(report.skipped)+'</p>';
  const stale=report.digest!==state.verified_digest;
  return (stale?'<p class="form-error">이 결과 이후 코드가 바뀌었습니다. 다시 확인하기 전 결과입니다.</p>':'')+(state.device_id?'<p class="hint">화면 캡처는 작업을 실행한 원격 컴퓨터에 보관됩니다.</p>':'')+'<div class="browser-pages">'+report.pages.map(p=>{const label=p.path+' · '+(VIEW[p.viewport]||p.viewport),src=p.screenshot&&!state.device_id?'/api/execution/browser-shot?run='+encodeURIComponent(report.run_id)+'&name='+encodeURIComponent(p.screenshot):'';
   const before=p.before&&!state.device_id?'/api/execution/browser-shot?run='+encodeURIComponent(report.run_id)+'&name='+encodeURIComponent(p.before):'';
   const compare=before&&src?'<div class="screen-pair">'+[[before,'변경 전'],[src,'변경 후']].map(([url,caption])=>'<a href="'+url+'" target="_blank" rel="noopener">'+caption+'<img loading="lazy" src="'+url+'" alt="'+esc(label)+' '+caption+'"></a>').join('')+'</div>':p.before_note?'<p class="hint">'+esc(p.before_note)+'</p>':'';
   return '<article class="browser-page"><div class="row between"><b>'+esc(label)+'</b><span class="tag '+(p.problems.length||p.notes.length?'attention':'done')+'">'+(p.problems.length?'문제 발견':p.notes.length?'참고 사항 있음':'오류 없음')+'</span></div>'+compare+(src&&!before?'<a class="browser-shot" data-image="'+esc(label)+' 화면 캡처" href="'+src+'" target="_blank" rel="noopener" aria-label="'+esc(label)+' 캡처 크게 보기"><img src="'+src+'" alt="'+esc(label)+' 화면 캡처" loading="lazy"></a>':'')+(p.problems.length?'<ul class="browser-problems">'+p.problems.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul>':'')+(p.notes.length?'<details open><summary>참고 '+p.notes.length+'건</summary><ul>'+p.notes.map(x=>'<li>'+esc(x)+'</li>').join('')+'</ul></details>':'')+clicksView(p,report,state,esc)+keyboardView(p,esc)+typingView(p,report,state,esc)+imeView(p,esc)+linksView(p,esc)+'</article>';}).join('')+'</div>'+(report.server_output?'<details><summary>서버 출력</summary><pre>'+esc(report.server_output)+'</pre></details>':'');
 }
 const memberStatus={pending:'대기',running:'검토 중',succeeded:'검토 완료',failed:'실패',stopped:'중단됨',cancelled:'취소됨'};
 const labels={dispatching:'원격 전달 확인 중',running:'진행 중',waiting_capacity:'실행 자리 대기',paused:'일시정지',needs_model:'담당 선택 필요',awaiting_plan:'계획 확인 필요',awaiting_approval:'변경 확인 필요',applying:'반영 중',applied:'반영 완료',cancelled:'종료됨',failed:'실패',needs_review:'반영 상태 확인 필요'};
 let generation=0,timer;function reset(){generation++;clearTimeout(timer);}
 // A unified diff split per file, so the review shows a file list instead of one long patch.
 function parsePatch(patch){
  const files=[];let current=null;
  for(const line of (patch||'').split('\n')){
   if(line.startsWith('diff --git ')){current={name:line.slice(line.indexOf(' b/')+3),lines:[],plus:0,minus:0};files.push(current);continue;}
   if(!current)continue;
   if(line.startsWith('+++ ')||line.startsWith('--- ')||line.startsWith('index ')||line.startsWith('new file')||line.startsWith('deleted file')||line.startsWith('similarity ')||line.startsWith('rename ')||line.startsWith('old mode')||line.startsWith('new mode')){if(line.startsWith('new file'))current.note='새 파일';if(line.startsWith('deleted file'))current.note='삭제';continue;}
   const kind=line.startsWith('@@')?'hunk':line[0]==='+'?'add':line[0]==='-'?'del':'context';
   if(kind==='add')current.plus++;if(kind==='del')current.minus++;current.lines.push([kind,line]);
  }
  return files;
 }
 async function mount({api,task,esc,roleRow,readRoles,roleGroup,readRoleGroup,legacy,local}){
  const gen=generation,host=document.querySelector('#automation-panel');if(!host)return;
  const reviewHost=document.querySelector('#review-panel'),historyHost=document.querySelector('#history-panel'),hosts=[host,reviewHost,historyHost].filter(Boolean);
  const alive=()=>generation===gen&&host.isConnected;
  let browserKey='',checkKey='',rejectedKey='',notesKey='',questionsKey='',questionsDirty=false,preparationKey='',parallelKey='',state=null,authorized=false,busy=false,request=null,digest=null,files=[],selectedFile=0,resumeKey='',polling=false,planKey='',planRevision=0,planDirty=false,loaded=false;
  host.innerHTML='<div class="row between"><h2>자동 진행</h2><span class="hint" id="flow-budget"></span></div><p class="hint">AI 작업 준비 → 설계 → 계획 확인 → 구현 → 검증 명령 → 브라우저 확인(선택) → AI 테스트·검수 → 변경 확인. 기본은 계획과 원본 반영을 직접 승인합니다.</p><div id="flow-callout" class="callout" role="status" hidden></div><div id="flow-setup"><div class="execution-controls three"><label>검증 방법<select id="flow-preset"><option value="python">Python unittest</option><option value="pytest">pytest</option><option value="npm">npm test</option><option value="gradle">Gradle (오프라인)</option><option value="gradlew">Gradle Wrapper (오프라인)</option><option value="custom">직접 지정</option></select></label><label>자동 수정 횟수<select id="flow-retries"><option value="0">0회</option><option value="1" selected>1회</option><option value="2">2회</option></select></label><label>누적 실행 시간<select id="flow-budget-select"><option value="300">5분</option><option value="900">15분</option><option value="1800" selected>30분</option><option value="3600">60분</option></select></label></div><label class="section-gap">검증 명령 (인수 배열)<input id="flow-validation" aria-label="검증 명령" value="[&quot;python3&quot;,&quot;-m&quot;,&quot;unittest&quot;,&quot;discover&quot;]" spellcheck="false"></label><p class="hint">프로젝트의 실제 테스트 명령을 지정하세요. 검증 명령은 네트워크 접근 없이 별도 작업본에서 실행됩니다. Gradle은 격리 캐시를 사용하므로 필요한 배포본·의존성이 없으면 준비 실패를 표시합니다.</p><div id="flow-browser" hidden></div></div><section id="flow-preparation" class="section-gap" aria-live="polite" hidden></section><section id="flow-questions" class="flow-questions section-gap" hidden></section><section id="flow-check" class="flow-questions section-gap" hidden></section><section id="flow-rejected" class="flow-questions section-gap" hidden></section><section id="flow-plan" class="flow-plan section-gap" hidden><div class="row between"><h3>작업 계획</h3><span id="flow-plan-version" class="flow-plan-version"></span></div><p class="hint">범위·순서·완료 조건을 확인하세요. 승인 전에는 구현하지 않습니다.</p><textarea id="flow-plan-text" aria-label="작업 계획" maxlength="20000"></textarea><p id="flow-plan-read" class="flow-plan-read" hidden></p><div class="actions"><button type="button" id="flow-plan-save">계획 저장</button><button type="button" id="flow-plan-approve" class="primary">이 계획으로 구현 시작</button></div></section><p id="flow-info" class="hint"></p><p id="flow-error" class="form-error" role="alert"></p><div id="flow-resume" hidden><h3>이어받을 담당</h3><p class="hint">같은 작업본과 이전 답변을 전달합니다. 모델의 대화 메모리 전체를 옮기지는 않습니다. 사용 한도에 걸렸다면 다른 도구·모델을 골라 이어가세요.</p><div id="flow-assignment"></div><button type="button" id="flow-resume-button">선택한 담당으로 재개</button></div><div class="actions"><button type="button" id="flow-start" class="primary" disabled>자동 진행 시작</button><button type="button" id="flow-pause" hidden>일시정지</button><button type="button" id="flow-cancel" hidden>자동 진행 종료</button><button type="button" id="flow-open-review" hidden>변경·검증 열기 →</button></div><div class="flow-reports section-gap"><h3>작업 보고서</h3><p class="hint">목표·계획·결정 질문과 답·변경 내용·검증 결과·실행 이력을 저장된 기록으로 정리합니다. AI를 호출하지 않습니다. 파일은 프로젝트 폴더의 task-reports/에 MD와 HTML로 저장되며 작업 시작을 막지 않습니다.</p><div class="actions"><a class="button" id="task-report-view" target="_blank" rel="noopener">HTML로 보기</a><button type="button" id="task-report-save">보고서 파일 저장 (MD·HTML)</button></div><p id="task-report-info" class="hint" role="status"></p></div>';
  if(reviewHost)reviewHost.innerHTML='<h2>변경·검증</h2><div id="review-state" class="callout" role="status"></div><div class="equal section-gap"><section><h3>검증 근거</h3><dl id="flow-evidence" class="key-values"></dl></section><section><h3>독립 검수</h3><div id="flow-parallel"></div></section></div><section class="section-gap"><h3>브라우저 확인</h3><div id="flow-browser-result"></div></section><div class="row between section-gap"><h3>변경 파일</h3><button type="button" id="flow-diff" disabled>변경 불러오기</button></div><p id="review-error" class="form-error" role="alert"></p><div id="flow-review" hidden><div class="review-summary" id="flow-summary"></div><div class="review-layout"><div id="flow-files" class="file-list" role="group" aria-label="변경 파일 목록"></div><div class="diff-box"><div class="diff-head" id="flow-file-name"></div><div id="flow-patch" class="diff-scroll" tabindex="0" aria-label="변경 코드"></div></div></div></div><section id="flow-notes" class="flow-questions section-gap" hidden></section><div class="approval-bar"><div><h3 id="apply-title">이 변경을 원본에 반영할까요?</h3><small id="apply-note"></small></div><div class="actions"><button type="button" id="flow-revise-toggle" aria-expanded="false" aria-controls="flow-revise-form" hidden>수정 요청</button><button type="button" id="flow-apply" class="primary" disabled>확인한 변경을 원본에 반영</button></div></div><form id="flow-revise-form" class="section-gap" hidden><label>어떤 부분을 수정할까요?<textarea id="flow-feedback" aria-label="수정 요청" required maxlength="5000" placeholder="예: 오류 안내 문구를 더 구체적으로 바꾸고 기존 입력값은 유지해 주세요."></textarea></label><p class="hint">구현 담당에게 전달하고 프로그램 검증·AI 테스트·검수를 다시 진행합니다. 원본은 바뀌지 않습니다.</p><div class="actions"><button type="button" id="flow-revise-cancel">취소</button><button type="submit" id="flow-revise" class="primary">수정 후 다시 검증</button></div></form><div id="flow-revisions" class="section-gap"></div>';
  if(historyHost)historyHost.innerHTML='<h2>자동 진행 기록</h2><p class="hint">자동 진행마다 거친 단계와 각 실행의 출력을 확인합니다.</p><div id="flow-history"></div>';
  const q=s=>{for(const h of hosts){const n=h.querySelector(s);if(n)return n;}return null;},finished=s=>['applied','cancelled','failed'].includes(s);
  const controls=local&&!legacy?WorkspaceControls.mount({q,task,esc,api,act,getState:()=>state,changed:()=>{request=null;}}):null;
  const openTab=tab=>document.dispatchEvent(new CustomEvent('workspace-tab',{detail:tab}));
  function drawFiles(){
   q('#flow-summary').innerHTML=files.length?'<span><b>'+files.length+'</b> 파일 변경</span><span class="plus">+'+files.reduce((n,f)=>n+f.plus,0)+'줄</span><span class="minus">−'+files.reduce((n,f)=>n+f.minus,0)+'줄</span><span id="diff-apply-state">'+(state?.status==='applied'?'작업본 → 원본 · 반영 완료':'작업본 → 원본 · 아직 반영 전')+'</span>':'<span>변경된 파일이 없습니다.</span>';
   q('#flow-files').innerHTML=files.map((f,i)=>'<button type="button" data-file="'+i+'" class="'+(i===selectedFile?'active':'')+'" aria-pressed="'+(i===selectedFile)+'"><span>'+esc(f.name)+'</span><small>'+(f.note?esc(f.note)+' · ':'')+'+'+f.plus+' −'+f.minus+'</small></button>').join('');
   const file=files[selectedFile];q('#flow-file-name').textContent=file?file.name:'';
   q('#flow-patch').innerHTML=file?file.lines.slice(0,4000).map(([kind,line])=>'<div class="diff-line '+kind+'">'+esc(line)+'</div>').join('')+(file.lines.length>4000?'<div class="diff-line hunk">표시 한도를 넘는 '+(file.lines.length-4000)+'줄은 생략했습니다.</div>':''):'<div class="diff-line context">변경 없음</div>';
   q('#flow-files').querySelectorAll('[data-file]').forEach(b=>b.onclick=()=>{selectedFile=Number(b.dataset.file);drawFiles();});
  }
  let calloutKey='';
  function draw(){
   WorkspaceStage.update('flow',state);
   controls?.render(state,authorized);
   q('#run-confirm')?.querySelectorAll('button').forEach(b=>b.disabled=busy||!authorized);
   const preparation=state?.preparation,preparing=state?.stage==='preparation',prepKey=JSON.stringify([preparation,preparing,state?.status,state?.tool_report]);
   q('#flow-preparation').hidden=!preparation&&!preparing;
   if(prepKey!==preparationKey){preparationKey=prepKey;q('#flow-preparation').innerHTML=preparation?preparationView(preparation,esc,state.tool_report||[]):'<div class="preparation-summary"><h3>AI 작업 준비</h3><p>'+(runningPreparation(state)?'프로젝트 맥락을 읽고 필요한 역할과 완료 조건을 정리하고 있습니다. 준비가 끝나면 설계로 자동 진행합니다.':'작업 준비가 중단되었습니다. 아래 실행 상태를 확인하세요.')+'</p><p class="hint">조율: 설계 AI · 파일 변경 없음 · 직군은 AI가 선정</p></div>';}
   const asked=state?.preparation?.question_details||[],waiting=state?.status==='paused'&&!!state.questions_pending,askKey=JSON.stringify([state?.id,asked,state?.answers,waiting,authorized,finished(state?.status)]);
   q('#flow-questions').hidden=!asked.length;
   if(asked.length&&askKey!==questionsKey&&!questionsDirty){questionsKey=askKey;q('#flow-questions').innerHTML=questionsView(asked,state,waiting,authorized,finished(state.status),task,esc);}
   const pending=state?.status==='paused'?state.unverified_pending:null,pendingKey=pending?pending.id+':'+authorized:'';
   q('#flow-check').hidden=!pending;
   if(pendingKey!==checkKey){checkKey=pendingKey;q('#flow-check').innerHTML=pending?checkView(pending,authorized,esc):'';}
   const rejected=state?.status==='paused'?state.rejected_pending:null,rejectedNow=rejected?rejected.id+':'+authorized:'';
   q('#flow-rejected').hidden=!rejected;
   if(rejectedNow!==rejectedKey){rejectedKey=rejectedNow;q('#flow-rejected').innerHTML=rejected?rejectedView(rejected,authorized,esc):'';}
   const groups=[...(state?.review_history||[]),...(state?.parallel_group?[state.parallel_group]:[])];
   if(q('#flow-parallel')&&parallelKey!==JSON.stringify([groups,!!state])){parallelKey=JSON.stringify([groups,!!state]);q('#flow-parallel').innerHTML=groups.length?groups.map(g=>'<section class="parallel-results"><h4>'+esc(stages[g.stage])+' · '+(g.round?'교차 검토':'독립 검토')+'</h4><div class="parallel-members">'+g.members.map((m,i)=>'<article class="parallel-member"><b>'+esc(m.assignment.tool)+' · '+esc(m.assignment.model||'기본 모델')+' · 담당 '+(i+1)+'</b><p>'+esc(memberStatus[m.status]||m.status)+(m.result?' · '+verdictName(m.result):'')+'</p>'+(m.result?'<p>'+esc(m.result.summary)+'</p>':'')+(m.error?'<p class="form-error">'+esc(m.error)+'</p>':'')+'</article>').join('')+'</div>'+(g.result?'<p><b>통합 판정: '+(g.result.disagreement?'의견 불일치':g.result.approved?'전원 통과':g.result.verdict==='unverified'?'결함 없음 · 직접 확인 필요':'수정 필요')+'</b></p>'+g.result.findings.map(f=>'<details><summary>'+esc(f.severity+' · '+f.title)+'</summary><p>'+esc(f.file)+'</p>'+f.evidence_by_reviewer.map(e=>'<p>담당 '+e.reviewer+': '+esc(e.evidence)+'<br>재현: '+esc(e.reproduction)+'</p>').join('')+'</details>').join(''):'')+'</section>').join(''):'<p class="hint">'+(state?.review?'검수 담당 1명이 검토했습니다. 여러 담당의 개별 결과는 테스트·검수 담당을 2명 이상 지정했을 때 표시됩니다.':'아직 검수 결과가 없습니다 · 미검증')+'</p>';}
   const locked=state&&!finished(state.status),running=['running','waiting_capacity','dispatching'].includes(state?.status),paused=['paused','needs_model'].includes(state?.status);
   const badge=document.querySelector('#task-status');if(badge&&state&&(locked||state.status==='applied'||state.undone_at)){badge.textContent=state.scheduled?'시작 예약':state.undone_at?'반영 취소됨':labels[state.status]||state.status;badge.className='tag '+(running||state.status==='applying'?'running':state.status==='applied'?'done':'attention');}
   q('#flow-budget').textContent=state?'시간 한도 '+Math.round((state.max_seconds||1800)/60)+'분 · 최대 '+(state.max_runs||12)+'회 실행 · 자동 수정 '+state.retries+'/'+state.max_retries:'';
   q('#flow-info').textContent=state?(state.error||''):!loaded?'자동 진행 상태를 확인하고 있습니다…':authorized?'아직 시작하지 않았습니다. 검증 방법을 확인하고 시작하세요.':'이 브라우저에는 실행 권한이 없습니다. bin 폴더에서 ./kanban open으로 연 창에서 시작하세요.';
   const callout=q('#flow-callout'),call={awaiting_plan:['계획을 확인해 주세요','아래 작업 계획을 읽고 필요하면 고친 뒤 승인하세요. 승인 전에는 구현하지 않습니다.'],awaiting_approval:['변경을 확인해 주세요','검증과 검수를 마쳤습니다. 변경·검증 탭에서 파일별 변경을 확인하고 반영하세요.'],needs_model:['이어받을 담당을 선택하세요','사용 한도 등으로 멈췄습니다. 작업본과 마지막 응답은 보존되어 있습니다.'],paused:rejected?['남은 지적을 어떻게 할지 골라 주세요','AI가 아직 통과시키지 않았습니다. 아래에서 지적을 읽고 이대로 진행하거나, 담당을 골라 다시 고치게 하세요.']:pending?['직접 확인해 주세요',(pending.result.accepted_by_user?'':'AI가 결함은 찾지 못했지만 ')+'확인하지 못한 항목이 있습니다. 아래에서 확인 결과를 알려 주면 이어서 진행합니다. 담당을 바꿔 재개하면 AI가 이 단계를 다시 검수합니다.']:state?.questions_pending?['결정 질문에 답해 주세요','AI가 설계 전에 확인을 요청했습니다. 아래 질문에 답하면 설계를 시작합니다. 답하지 않고 재개하면 미확정인 채로 설계합니다.']:['일시정지 상태입니다','이어받을 담당을 확인하고 재개하세요.'],needs_review:['반영 상태를 직접 확인하세요',(state?.error||'원본 반영 중 문제가 생겼습니다.')+' 원본 폴더를 확인한 뒤 아래에서 고르세요. 고른 내용이 원본과 맞는지 먼저 검사합니다.'],failed:['자동 진행이 실패했습니다',state?.error||'실행 이력에서 출력을 확인하세요.'],applied:['원본에 반영했습니다','Git 커밋·푸시는 하지 않았습니다. 필요하면 직접 진행하세요.']}[state?.status];
   const exits=state?.status==='needs_review'?[['settle','applied','원본에 반영됨'],['settle','retry','반영 안 됨 · 다시 반영 준비'],['settle','cancelled','반영하지 않고 종료']]:paused&&state.approved_version?[['restore','','수정 전 승인 대기 변경으로 되돌리기']]:[];
   const calloutNow=JSON.stringify([call,exits,busy||!authorized]);callout.hidden=!call;
   if(call&&calloutNow!==calloutKey)callout.innerHTML='<div><h3>'+esc(call[0])+'</h3><p>'+esc(call[1])+(exits[0]?.[0]==='restore'?' 수정 요청 전에 검증·검수를 마친 변경이 보관되어 있습니다.':'')+'</p>'+(exits.length?'<div class="actions">'+exits.map(([action,result,label])=>'<button type="button" data-exit="'+action+'" data-result="'+result+'"'+(busy||!authorized?' disabled':'')+'>'+esc(label)+'</button>').join('')+'</div>':'')+'</div>';
   calloutKey=calloutNow;
   q('#flow-setup').hidden=!!locked;q('#flow-start').hidden=!!locked;q('#flow-start').disabled=busy||!authorized||task.archived||!loaded;q('#flow-start').textContent=state?'새 자동 진행 시작':'자동 진행 시작';
   for(const [id,show] of [['pause',running],['cancel',locked&&!['applying','needs_review'].includes(state?.status)],['resume-button',paused]]){q('#flow-'+id).hidden=!show;q('#flow-'+id).disabled=busy||!authorized;}
   q('#flow-open-review').hidden=!state?.parent;
   q('#flow-resume').hidden=!paused;
   if(paused){const role=state.restart_code?'code':state.stage==='preparation'?'plan':['validate','browser'].includes(state.stage)?'test':state.stage,key=state.id+':'+role+':'+state.status;if(key!==resumeKey){resumeKey=key;q('#flow-assignment').innerHTML=roleGroup(role,state.roles[role]);}}
   const execution=document.querySelector('#execution-panel');if(execution){execution.dataset.flowLocked=String(!!locked);execution.dispatchEvent(new Event('flow-state'));}
   document.querySelectorAll('[data-action="edit"],[data-action="archive-task"]').forEach(b=>{if(locked)b.disabled=true;});
   const awaiting=state?.status==='awaiting_plan';q('#flow-plan').hidden=!state?.plan&& !awaiting;q('#flow-plan-text').hidden=!awaiting;q('#flow-plan-read').hidden=awaiting;q('#flow-plan-read').textContent=state?.plan||'';
   q('#flow-plan-version').textContent=state?.plan_revision?'버전 '+state.plan_revision+(state.approved_plan_revision?' · 승인한 버전 '+state.approved_plan_revision:' · 승인 전'):'';
   const key=state?.id+':'+state?.plan_revision;if(awaiting&&key!==planKey&&!planDirty){planKey=key;planRevision=state.plan_revision;q('#flow-plan-text').value=state.plan||'';}
   for(const id of ['save','approve']){q('#flow-plan-'+id).hidden=!awaiting;q('#flow-plan-'+id).disabled=busy||!authorized;}
   if(!reviewHost)return;
   const status=state?.status,verified=!!state?.verified_digest;
   const browserNow=JSON.stringify([state?.id,state?.browser,state?.verified_digest,!!state?.browser_check]);if(browserNow!==browserKey){browserKey=browserNow;q('#flow-browser-result').innerHTML=browserView(state,esc);}
   const validated=state?.validation_result?.digest===state?.verified_digest?state?.validation_result?.result:null,command=(state?.validation||[]).join(' ')||'명령 없음';
   const validationText=(validated==='pass'?'통과':validated==='empty'?'실행된 테스트 0건 · 통과로 세지 않음':validated==='fail'?'실패':verified&&!state.validation_result&&['browser','test','review'].includes(state.stage)?'명령 정상 종료 · 테스트 실행 수 기록 없음':'미검증')+' · '+command;
   const checked=(state?.confirmations||[]).filter(c=>c.digest===state.verified_digest).flatMap(c=>c.items.filter(i=>i.result==='ok'));
   q('#review-state').innerHTML=!state?'<div><h3>아직 검증할 변경이 없습니다</h3><p>자동 진행을 시작하면 검증 결과와 변경을 여기에서 확인합니다. 직접 실행한 변경은 대화 탭의 "작업본 변경 보기"에서 볼 수 있습니다.</p></div>':status==='awaiting_approval'?'<div><h3>변경을 확인해 주세요</h3><p>'+(validated==='empty'?'AI 검수를 마쳤습니다. 검증 명령이 실행한 테스트는 0건이라 프로그램 검증은 통과로 세지 않았습니다.':'프로그램 검증과 AI 검수를 마쳤습니다.')+(checked.length?' AI가 확인하지 못한 '+checked.length+'개 항목은 직접 확인했습니다.':'')+(keptNotes(state).length?' 고치지 않고 남긴 AI 지적 '+keptNotes(state).length+'건을 아래에서 확인하세요.':'')+' 원본에는 아직 반영하지 않았습니다.</p></div>':status==='applied'?'<div><h3>원본에 반영했습니다</h3><p>확인한 변경을 원본 폴더에 적용했습니다. Git 커밋·푸시는 하지 않았습니다.</p></div>':status==='needs_review'?'<div><h3>반영 상태를 직접 확인하세요</h3><p>'+esc(state.error||'원본 반영 중 문제가 생겼습니다.')+'</p></div>':status==='applying'?'<div><h3>원본에 반영하고 있습니다</h3><p>완료될 때까지 기다려 주세요.</p></div>':finished(status)?'<div><h3>'+(status==='failed'?'자동 진행이 실패했습니다':'자동 진행을 종료했습니다')+'</h3><p>이 진행의 변경은 원본에 반영하지 않았습니다.'+(state.error?' '+esc(state.error):'')+'</p></div>':'<div><h3>아직 검증을 마치지 않았습니다</h3><p>현재 단계: '+esc(stages[state.stage]||state.stage)+' · '+esc(labels[status]||status)+'. 검증과 검수가 끝나면 반영할 수 있습니다.</p></div>';
   if(state?.undone_at)q('#review-state').textContent='원본 반영을 되돌렸습니다. 작업본은 남아 있습니다.';
   q('#review-state').className='callout'+(status==='awaiting_approval'?' attention':status==='applied'?' done':'');
   q('#flow-evidence').innerHTML=(state?[['프로그램 검증',validationText],['검증한 코드',state.verified_digest||'아직 없음'],['AI 검수',state.review?.summary||'기록된 최종 검수 없음 · 미검증'],...(checked.length?[['직접 확인한 항목',checked.map(i=>i.item+(i.note?' ('+i.note+')':'')).join(' / ')]]:[]),['승인한 계획',state.approved_plan_revision?'버전 '+state.approved_plan_revision:'승인 전'],['자동 수정',state.retries+'/'+state.max_retries+'회']]:[['프로그램 검증','미검증'],['AI 검수','미검증']]).map(([k,v])=>'<dt>'+k+'</dt><dd>'+esc(v)+'</dd>').join('');
   q('#flow-diff').disabled=busy||!state?.parent;q('#flow-diff').textContent=digest?'변경 다시 불러오기':'변경 불러오기';
   q('#flow-revise-toggle').hidden=status!=='awaiting_approval';q('#flow-revise-toggle').disabled=busy||!authorized;
   q('#flow-revise').disabled=busy||!authorized||status!=='awaiting_approval';
   const notes=keptNotes(state),notesOpen=status==='awaiting_approval'&&authorized,notesNow=JSON.stringify([state?.id,notes,notesOpen]);q('#flow-notes').hidden=!notes.length;
   if(notesNow!==notesKey){notesKey=notesNow;q('#flow-notes').innerHTML=notes.length?notesView(notes,notesOpen,esc):'';}
   if(status!=='awaiting_approval'){q('#flow-revise-form').hidden=true;q('#flow-revise-toggle').setAttribute('aria-expanded','false');}
   q('#flow-revisions').innerHTML=(state?.revisions||[]).length?'<h3>전달한 수정 요청</h3>'+(state.revisions||[]).map((r,i)=>'<details><summary>'+esc('수정 요청 '+(i+1)+' · '+new Date(r.created_at).toLocaleString('ko-KR'))+'</summary><p class="feedback-text">'+esc(r.text)+'</p></details>').join(''):'';
   q('#apply-title').textContent=state?.undone_at?'원본 반영 취소됨':status==='applied'?'원본 반영 완료':status==='awaiting_approval'?'이 변경을 원본에 반영할까요?':'변경 확인 후 원본에 반영';
   if(q('#diff-apply-state'))q('#diff-apply-state').textContent=state?.undone_at?'원본 반영 취소됨':status==='applied'?'작업본 → 원본 · 반영 완료':'작업본 → 원본 · 아직 반영 전';
   const incomplete=state?.automation?.criteria?.length&&(!state.criteria_check||state.criteria_check.digest!==state.verified_digest||state.criteria_check.items.some(v=>v!=='verified'));
   q('#flow-apply').disabled=!!incomplete||busy||!authorized||!digest||status!=='awaiting_approval';q('#flow-apply').textContent=state?.undone_at?'반영 취소됨':status==='applied'?'반영 완료':'확인한 변경을 원본에 반영';
   q('#apply-note').textContent=incomplete&&status==='awaiting_approval'?'완료 조건별 검증 결과를 저장하세요.':state?.undone_at?'원본에서 이번 변경을 제거했습니다.':status==='applied'?'이미 반영했습니다.':status!=='awaiting_approval'?'검증·검수를 마친 뒤 반영할 수 있습니다.':!authorized?'이 브라우저에는 실행 권한이 없습니다. ./kanban open으로 연 창에서 반영하세요.':!digest?'먼저 변경을 불러와 확인하세요. 확인한 내용과 검증한 코드가 같을 때만 반영합니다.':'원본이 바뀌었거나 검증한 코드와 다르면 중단합니다. 수정이 필요하면 수정 요청으로 다시 검증할 수 있습니다. Git 커밋·푸시는 하지 않습니다.';
  }
  async function tick(){if(!alive()||polling)return;polling=true;clearTimeout(timer);try{const data=await api('execution/flows?task='+task.id);if(!alive())return;loaded=true;state=data.flows.find(f=>!finished(f.status))||data.flows[0]||null;const history=q('#flow-history');if(history){const expanded=new Set([...history.querySelectorAll('details[open]')].map(n=>n.dataset.flow));history.innerHTML=data.flows.map(f=>'<details data-flow="'+esc(f.id)+'"'+(expanded.has(f.id)?' open':'')+'><summary>'+esc(new Date(f.created_at||f.updated_at).toLocaleString('ko-KR')+' · '+(labels[f.status]||f.status))+'</summary>'+((f.attempts||[]).map(a=>'<div class="flow-attempt"><span>'+esc(stages[a.stage]||a.stage)+'</span><button type="button" data-flow-run="'+esc(a.run_id)+'">출력 보기</button></div>').join('')||'<p class="hint">기록된 실행이 없습니다.</p>')+'</details>').join('')||'<p class="hint">아직 자동 진행을 시작하지 않았습니다.</p>';history.querySelectorAll('[data-flow-run]').forEach(b=>b.onclick=()=>{openTab('chat');document.querySelector('#execution-panel')?.dispatchEvent(new CustomEvent('select-run',{detail:b.dataset.flowRun}));});}draw();}catch(e){if(alive()){q('#flow-error').textContent=e.message;WorkspaceStage.error('flow');}}finally{polling=false;if(alive())timer=setTimeout(tick,2000);}}
  async function act(fn,target='#flow-error'){if(busy)return;busy=true;q('#flow-error').textContent='';if(q('#review-error'))q('#review-error').textContent='';draw();try{await fn();if(alive())await tick();}catch(e){if(alive())(q(target)||q('#flow-error')).textContent=e.message;}finally{busy=false;if(alive())draw();}}
  q('#flow-callout').addEventListener('click',e=>{const button=e.target.closest('[data-exit]');if(!button)return;const {exit,result}=button.dataset;act(async()=>{state=await api('execution/flow-action/'+state.id,'POST',{action:exit,...(result?{result}:{})});digest=null;files=[];if(q('#flow-review'))q('#flow-review').hidden=true;});});
  q('#flow-plan-text').oninput=()=>{planDirty=true;};
  const sendAnswers=proceed=>act(async()=>{const form=q('#flow-questions-form'),count=state.preparation.question_details.length;
   const answers=Array.from({length:count},(_,i)=>({choice:form.querySelector('input[name="q'+i+'"]:checked')?.value||'',detail:form.elements['d'+i].value.trim()}));
   state=await api('execution/flow-action/'+state.id,'POST',{action:'answers',answers,extra:form.elements.extra.value.trim(),proceed});questionsDirty=false;questionsKey='';},'#flow-questions-error');
  q('#flow-questions').addEventListener('input',()=>{questionsDirty=true;});
  q('#flow-questions').addEventListener('click',e=>{if(e.target.id==='flow-answers-save')sendAnswers(false);});
  q('#flow-questions').addEventListener('submit',e=>{e.preventDefault();sendAnswers(true);});
  q('#flow-check').addEventListener('input',()=>{q('#flow-check').querySelectorAll('textarea').forEach((n,i)=>{const problem=q('#flow-check').querySelector('input[name="c'+i+'"]:checked')?.value==='problem';n.required=problem;});});
  q('#flow-check').addEventListener('submit',e=>{e.preventDefault();const form=e.target,pending=state?.unverified_pending;if(!pending)return;
   const items=pending.result.unverified.map((_,i)=>({result:form.querySelector('input[name="c'+i+'"]:checked')?.value||'',note:form.elements['n'+i].value.trim()}));
   act(async()=>{state=await api('execution/flow-action/'+state.id,'POST',{action:'confirm',pending:pending.id,items});digest=null;files=[];if(q('#flow-review'))q('#flow-review').hidden=true;},'#flow-check-error');});
  q('#flow-rejected').addEventListener('submit',e=>{e.preventDefault();const rejected=state?.rejected_pending;if(!rejected)return;
   act(async()=>{state=await api('execution/flow-action/'+state.id,'POST',{action:'accept',pending:rejected.id});digest=null;files=[];if(q('#flow-review'))q('#flow-review').hidden=true;},'#flow-rejected-error');});
  q('#task-report-view').href='/api/execution/task-report-html?id='+encodeURIComponent(task.id);
  q('#task-report-save').onclick=async()=>{const button=q('#task-report-save'),info=q('#task-report-info');button.disabled=true;info.textContent='';
   try{const saved=await api('execution/task-report','POST',{id:task.id});if(!alive())return;info.innerHTML='저장했습니다.<br>MD: <code>'+esc(saved.markdown)+'</code><br>HTML: <code>'+esc(saved.html)+'</code>'+(saved.questions?'<br>결정 질문: <code>'+esc(saved.questions)+'</code>':'');}
   catch(e){if(alive())info.textContent=e.message;}finally{button.disabled=false;}};
  for(const [id,approve] of [['save',false],['approve',true]])q('#flow-plan-'+id).onclick=()=>act(async()=>{state=await api('execution/flow-action/'+state.id,'POST',{action:'plan',revision:planRevision,text:q('#flow-plan-text').value,approve});planDirty=false;planKey='';});
  const commands={python:['python3','-m','unittest','discover'],pytest:['pytest'],npm:['npm','test'],gradle:['gradle','test','--offline','--no-daemon'],gradlew:['./gradlew','test','--offline','--no-daemon']};
  q('#flow-preset').onchange=()=>{if(commands[q('#flow-preset').value])q('#flow-validation').value=JSON.stringify(commands[q('#flow-preset').value]);else q('#flow-validation').focus();request=null;};
  q('#flow-validation').oninput=q('#flow-retries').onchange=q('#flow-budget-select').onchange=()=>{request=null;};
  q('#flow-start').onclick=()=>act(async()=>{let validation;try{validation=JSON.parse(q('#flow-validation').value);}catch{throw new Error('검증 명령은 ["python3","-m","unittest"] 같은 문자열 배열로 입력하세요.');}const browser=readBrowser(q('#flow-browser'));request=request||crypto.randomUUID().replaceAll('-','');state=await api('execution/flows/'+task.id,'POST',{id:request,revision:task.revision,preparation:true,validation,...(browser?{browser}:{}),max_retries:Number(q('#flow-retries').value),max_seconds:Number(q('#flow-budget-select').value),max_runs:Object.values(task.roles).some(a=>a.additional?.length)?20:12,...controls?.options(browser)});digest=null;files=[];if(q('#flow-review'))q('#flow-review').hidden=true;request=null;});
  for(const action of ['pause','cancel'])q('#flow-'+action).onclick=()=>act(async()=>{state=await api('execution/flow-action/'+state.id,'POST',{action});});
  q('#flow-resume-button').onclick=()=>act(async()=>{const row=q('#flow-assignment .role-row'),r=row.dataset.role,assignment=readRoleGroup(q('#flow-assignment'),r);state=await api('execution/flow-action/'+state.id,'POST',{action:'resume',assignment});digest=null;files=[];if(q('#flow-review'))q('#flow-review').hidden=true;});
  q('#flow-open-review').onclick=()=>openTab('review');
  if(reviewHost){
   q('#flow-revise-toggle').onclick=()=>{const form=q('#flow-revise-form');form.hidden=!form.hidden;q('#flow-revise-toggle').setAttribute('aria-expanded',String(!form.hidden));if(!form.hidden)q('#flow-feedback').focus();};
   q('#flow-revise-cancel').onclick=()=>{q('#flow-revise-form').hidden=true;q('#flow-revise-toggle').setAttribute('aria-expanded','false');q('#flow-revise-toggle').focus();};
   q('#flow-revise-form').onsubmit=e=>{e.preventDefault();const feedback=q('#flow-feedback').value.trim();if(!feedback){q('#flow-feedback').setCustomValidity('수정할 내용을 입력하세요.');q('#flow-feedback').reportValidity();return;}act(async()=>{state=await api('execution/flow-action/'+state.id,'POST',{action:'revise',feedback});digest=null;files=[];q('#flow-review').hidden=true;q('#flow-feedback').value='';q('#review-state').scrollIntoView({block:'nearest'});},'#review-error');};
   q('#flow-notes').addEventListener('change',()=>{q('#flow-notes [type=submit]').disabled=!q('#flow-notes input:checked');});
   q('#flow-notes').addEventListener('submit',e=>{e.preventDefault();const notes=keptNotes(state),cut=(s,n)=>s.length>n?s.slice(0,n)+'…':s;
    const text=[...e.target.querySelectorAll('input:checked')].map(n=>notes[Number(n.value)]).map(n=>'- '+cut(n.title,200)+' ('+cut(n.file,200)+')\n  근거: '+cut(n.evidence,500)+(n.reproduction?'\n  재현: '+cut(n.reproduction,300):'')).join('\n'),box=q('#flow-feedback');
    box.value=cut([box.value.trim(),'AI가 남긴 아래 지적을 고쳐 주세요.\n'+text].filter(Boolean).join('\n\n'),4990);box.setCustomValidity('');
    q('#flow-revise-form').hidden=false;q('#flow-revise-toggle').setAttribute('aria-expanded','true');box.focus();});
   q('#flow-feedback').oninput=()=>q('#flow-feedback').setCustomValidity('');
   q('#flow-diff').onclick=()=>act(async()=>{const value=await api('execution/flow-diff/'+state.id);if(!alive())return;digest=value.digest;files=parsePatch(value.patch);selectedFile=0;drawFiles();q('#flow-review').hidden=false;},'#review-error');
   q('#flow-apply').onclick=()=>act(async()=>{state=await api('execution/flow-action/'+state.id,'POST',{action:'apply',digest});digest=null;},'#review-error');
  }
  draw();
  try{const access=await api('execution/access');if(!alive())return;authorized=access.authorized&&access.available;
   if(!legacy)try{const saved=await api('collaboration/project-settings?board='+encodeURIComponent(task.board_id));if(alive()&&saved.browser_available!==undefined){const host=q('#flow-browser');host.innerHTML=browserOption(saved.browser,esc,'flow-browser-on');host.hidden=false;bindBrowser(host);host.addEventListener('input',()=>{request=null;});}if(alive()&&saved.validation){q('#flow-validation').value=JSON.stringify(saved.validation);q('#flow-preset').value=Object.keys(commands).find(k=>JSON.stringify(commands[k])===JSON.stringify(saved.validation))||'custom';}}catch{}
   await tick();}catch(e){if(alive())q('#flow-error').textContent=e.message;}
 }
 async function settings({api,esc}){
  const host=document.querySelector('#execution-settings'),gen=generation;if(!host)return;const alive=()=>gen===generation&&host.isConnected;
  try{
   const [access,config,remote]=await Promise.all([api('execution/access'),api('execution/configuration'),api('execution/remotes')]);if(!alive())return;
   const options=Array.from({length:8},(_,i)=>'<option value="'+(i+1)+'">'+(i+1)+'개</option>').join('');
   host.innerHTML='<h2>실행 컴퓨터</h2><p class="hint">동시 실행은 컴퓨터별로 기본 1개입니다. 구현·검증 명령은 작업본별로 직렬 실행합니다. 선택한 테스트·검수 담당은 읽기 전용으로 병렬 실행할 수 있습니다. 2명 동시 검토에는 한도 2 이상이 필요합니다.</p><div class="row"><label>Main 동시 실행<select id="execution-capacity">'+options+'</select></label><button id="execution-capacity-save">저장</button></div><p class="hint">실행 중에는 개수를 바꿀 수 없습니다. AI 사용량과 메모리는 실행 수에 따라 늘어납니다.</p><h3>Remote 실행 권한</h3><p class="hint">기록 연결과 별개입니다. 허용하면 이 Main에서 원격 AI 실행·파일 수정을 요청할 수 있습니다. 해제하면 실행 중인 원격 작업도 중단됩니다.</p><div id="execution-devices">'+remote.devices.map(d=>'<div class="remote-execution-row" data-device="'+esc(d.id)+'"><b>Remote / '+esc(d.alias||d.name||d.machine)+'</b><span>'+esc(d.status)+'</span><button data-remote-action="'+(d.execution_granted?'revoke':'authorize')+'">'+(d.execution_granted?'실행 권한 해제':'이 Main의 실행 허용')+'</button>'+(d.execution_granted?'<button data-remote-action="projects">프로젝트 갱신</button><label>동시 실행<select aria-label="원격 동시 실행"><option value="">선택</option>'+options+'</select></label><button data-remote-action="config">적용</button>':'')+'</div>').join('')+(remote.devices.length?'':'<p class="hint">연결된 원격 컴퓨터가 없습니다. 칸반 기록에서 먼저 연결하세요.</p>')+'</div><p id="execution-settings-message" role="status"></p>';
   host.querySelector('#execution-capacity').value=config.parallelism;
   if(!access.authorized){host.querySelectorAll('button,select').forEach(n=>n.disabled=true);host.querySelector('#execution-settings-message').textContent='bin 폴더에서 ./kanban open으로 실행 권한을 연결하세요.';}
   async function action(button,fn){button.disabled=true;try{await fn();if(alive())await settings({api,esc});}catch(e){if(alive())host.querySelector('#execution-settings-message').textContent=e.message;}finally{button.disabled=false;}}
   host.querySelector('#execution-capacity-save').onclick=e=>action(e.target,()=>api('execution/configuration','POST',{parallelism:Number(host.querySelector('#execution-capacity').value)}));
   host.querySelectorAll('[data-remote-action]').forEach(b=>b.onclick=()=>action(b,()=>{const row=b.closest('[data-device]'),a=b.dataset.remoteAction;return api('execution/remote-'+a+'/'+row.dataset.device,'POST',a==='config'?{parallelism:Number(row.querySelector('select').value)}:{});}));
  }catch(e){if(alive())host.textContent=e.message;}
 }
 return {reset,mount,settings,browserOption,bindBrowser,readBrowser,imeView};
})();

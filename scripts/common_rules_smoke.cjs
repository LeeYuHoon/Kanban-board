// UI integration against the real HTTP server and isolated workflow state.
// The QA server supplies stand-in CLIs; this is not evidence of real model behavior.
const {chromium}=require('../.local/browser-tools/node_modules/playwright');
const {spawn}=require('node:child_process'),{once}=require('node:events');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'workspace-rule-ui-'));
const out=path.join(root,'.local','workspace-common-rules-ui');fs.mkdirSync(out,{recursive:true});
const results=[];let server,browser,base,seedTask;
async function step(name,fn){await fn();results.push({name,passed:true});console.log('PASS '+name);}
(async()=>{try{
 let output='',stderr='';server=spawn('python3',['-u','scripts/workspace_qa_server.py',temp],{cwd:root,stdio:['ignore','pipe','pipe']});
 server.stdout.on('data',b=>output+=b);server.stderr.on('data',b=>stderr+=b);
 for(let i=0;i<400&&!/READY/.test(output);i++){if(server.exitCode!==null)throw Error(stderr);await new Promise(r=>setTimeout(r,50));}
 const match=/READY (\d+) ([a-f0-9]+)/.exec(output);assert.ok(match,stderr);base='http://127.0.0.1:'+match[1];seedTask=match[2];
 browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 const context=await browser.newContext({viewport:{width:1440,height:900}}),page=await context.newPage();page.setDefaultTimeout(20000);
 const errors=[];page.on('pageerror',e=>errors.push(e.message));
 const token=JSON.parse(fs.readFileSync(path.join(temp,'access.json'),'utf8')).token;
 await page.goto(base+'/#access='+token);await page.waitForFunction(()=>document.querySelector('#connection')?.textContent.includes('연결됨'));
 const api=async(route,method='GET',body)=>page.evaluate(async([route,method,body])=>{const r=await fetch('/api/'+route,{method,headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});const result=await r.json();if(!r.ok)throw Error(r.status+' '+JSON.stringify(result));return result;},[route,method,body]);
 const task=(await api('collaboration/tasks?archived=0')).tasks.find(t=>t.id===seedTask),board=task.board_id;
 const visit=async route=>{await page.goto(base+'/#'+route);await page.waitForFunction(()=>document.querySelector('#connection')?.textContent.includes('연결됨'));};
 const waitFlow=async(id,status)=>{const deadline=Date.now()+60000;let flow;while(Date.now()<deadline){flow=(await api('execution/flows?task='+id)).flows[0];if(flow?.status===status)return flow;if(['failed','paused','needs_model'].includes(flow?.status))throw Error(JSON.stringify({status:flow.status,error:flow.error,stage:flow.stage}));await new Promise(resolve=>setTimeout(resolve,300));}throw Error('Flow timeout: '+JSON.stringify(flow));};
 let first,second,mixed,flow,evidence;
 await step('시작 전: 고정 규칙·전달 근거가 없으면 미확인으로 표시',async()=>{
  await visit('task/'+seedTask+'/tools');await page.waitForSelector('#policy-evidence .policy-evidence-summary');
  assert.ok((await page.locator('#policy-current').textContent()).includes('승인된 규칙 없음'));
  assert.ok((await page.locator('#policy-evidence').textContent()).includes('아직 실행 기록이 없습니다'));
  assert.equal(await page.locator('#policy-evidence .policy-evidence-summary .done').count(),0);
 });
 await step('프로젝트 공통 규칙 승인: 원본 파일을 바꾸지 않고 본문·버전 저장',async()=>{
  const original=fs.readFileSync(path.join(temp,'project','AGENTS.md'),'utf8');await visit('project/'+board+'/method');await page.click('#policy-import');
  await page.fill('#policy-approval textarea','COMMON_RULE_V1: app.py만 변경하고 테스트와 규칙 문서는 수정하지 마세요. <img src=x onerror=alert(1)>');
  await page.check('#policy-approval [name=ack]');await page.click('#policy-approval button[type=submit]');await page.waitForFunction(()=>document.querySelector('#policy-current')?.textContent.includes('v1'));
  first=(await api('execution/policies?board='+board)).policy;assert.equal(first.version,1);assert.equal(fs.readFileSync(path.join(temp,'project','AGENTS.md'),'utf8'),original);
  await page.locator('#policy-current details summary').first().click();assert.ok((await page.locator('.policy-text').textContent()).includes('COMMON_RULE_V1'));assert.equal(await page.locator('#policy-current img').count(),0);
 });
 await step('혼합 담당 실행: 최초 실행에 규칙 v1 고정',async()=>{
  const roles=Object.fromEntries(['plan','code','test','review'].map(r=>[r,{tool:['plan','review'].includes(r)?'claude':'codex',model:'qa',effort:'medium'}]));
  mixed=await api('collaboration/tasks','POST',{id:require('node:crypto').randomUUID().replaceAll('-',''),board_id:board,title:'혼합 담당 규칙 확인',goal:'app.py의 ANSWER를 42로 수정하세요.',roles});
  await api('execution/flows/'+mixed.id,'POST',{id:require('node:crypto').randomUUID().replaceAll('-',''),revision:mixed.revision,preparation:true,validation:['python3','-m','unittest','test_app'],max_retries:0});
  flow=await waitFlow(mixed.id,'awaiting_plan');const pinned=await api('execution/task-policy?task='+mixed.id);assert.ok(pinned.policy,JSON.stringify({task:mixed.id,flow,policy:pinned,runs:await api('execution/runs?task='+mixed.id)}));assert.equal(pinned.policy.sha256,first.sha256);
 });
 await step('진행 중 프로젝트 v2 승인: 기존 작업은 v1 유지, 화면에서 차이 설명',async()=>{
  const draft=await api('execution/policy-preview','POST',{board_id:board});second=await api('execution/policy-approve','POST',{draft_id:draft.id,body:'COMMON_RULE_V2: 새 작업은 새로운 기준으로 진행합니다.',acknowledged:true});
  assert.equal(second.version,2);await visit('task/'+mixed.id+'/tools');await page.waitForSelector('.policy-version-note');
  assert.ok((await page.locator('.policy-overview').textContent()).includes('이 작업에 고정됨v1'));assert.ok((await page.locator('.policy-overview').textContent()).includes('프로젝트 최신 규칙v2'));
  assert.ok((await page.locator('.policy-version-note').textContent()).includes('기존 v1 본문을 계속 사용'));await page.locator('#policy-current details summary').first().click();
  assert.ok((await page.locator('.policy-text').textContent()).includes('COMMON_RULE_V1'));assert.ok(!(await page.locator('.policy-text').textContent()).includes('COMMON_RULE_V2'));
 });
 await step('승인 후 Claude→Codex→Claude 전달·계획·작업본 근거 연결',async()=>{
  await api('execution/flow-action/'+flow.id,'POST',{action:'plan',revision:flow.plan_revision,text:flow.plan,approve:true});flow=await waitFlow(mixed.id,'awaiting_approval');
  await page.click('#policy-refresh');await page.waitForFunction(()=>document.querySelector('#policy-evidence')?.textContent.includes('단계별 전달 기록'));
  evidence=await api('execution/task-evidence?task='+mixed.id);assert.ok(evidence.summary.switches>=2);assert.equal(evidence.summary.policy_consistent,true);assert.equal(evidence.summary.delivery_consistent,true);
  assert.equal(evidence.summary.plan_consistent,true);assert.equal(evidence.summary.workspace_consistent,true);
  assert.ok(evidence.runs.every(r=>r.policy_version===1&&r.policy_sha256===first.sha256));
  await page.locator('.policy-run-evidence summary').click();assert.ok((await page.locator('.policy-run-evidence').textContent()).includes('승인한 계획 전달'));assert.ok((await page.locator('.policy-run-evidence').textContent()).includes('같은 작업본'));
  assert.ok((await page.locator('.policy-boundaries').textContent()).includes('자연어 규칙까지 자동 준수한다고 보장하지 않습니다'));
 });
 await step('전달 기록 없는 과거 실행: 통과 표시로 대체하지 않음',async()=>{
  const pattern='**/api/execution/task-evidence?*',handler=async route=>{const response=await route.fetch(),data=await response.json();data.summary.delivery_consistent=null;for(const r of data.runs){r.delivery_check='not_recorded';r.prompt_sha256=null;}await route.fulfill({response,json:data});};
  await page.route(pattern,handler);try{await page.click('#policy-refresh');await page.waitForFunction(()=>document.querySelector('.policy-evidence-summary')?.textContent.includes('공통 본문 전달판단할 기록 없음'));await page.locator('.policy-run-evidence summary').click();assert.ok((await page.locator('.policy-run-evidence').textContent()).includes('전달 기록 없음'));assert.equal(await page.locator('.policy-run-evidence td').filter({hasText:'전달 확인'}).count(),0);}finally{await page.unroute(pattern,handler);}
 });
 await step('불일치 근거: 확인 필요 표시와 상세 자동 펼치기',async()=>{
  const pattern='**/api/execution/task-evidence?*',handler=async route=>{const response=await route.fetch(),data=await response.json();data.summary.policy_consistent=false;data.runs[0].policy_check='mismatch';await route.fulfill({response,json:data});};
  await page.route(pattern,handler);try{await page.click('#policy-refresh');await page.waitForFunction(()=>document.querySelector('.policy-run-evidence')?.open);assert.ok((await page.locator('.policy-evidence-summary').textContent()).includes('규칙 고정확인 필요'));assert.ok((await page.locator('.policy-run-evidence').textContent()).includes('불일치'));}finally{await page.unroute(pattern,handler);}
 });
 await step('전송 미완료: 준비 기록만으로 전달 성공을 표시하지 않음',async()=>{
  const pattern='**/api/execution/task-evidence?*',handler=async route=>{const response=await route.fetch(),data=await response.json();data.summary.delivery_consistent=null;data.runs[0].delivery_check='not_sent';await route.fulfill({response,json:data});};
  await page.route(pattern,handler);try{await page.click('#policy-refresh');await page.waitForFunction(()=>document.querySelector('.policy-evidence-summary')?.textContent.includes('공통 본문 전달판단할 기록 없음'));await page.locator('.policy-run-evidence summary').click();assert.ok((await page.locator('.policy-run-evidence').textContent()).includes('전송 완료 미확인'));}finally{await page.unroute(pattern,handler);}
 });
 await step('상세 목록 제한: 요약은 전체 실행 기준임을 표시',async()=>{
  const pattern='**/api/execution/task-evidence?*',handler=async route=>{const response=await route.fetch(),data=await response.json();data.complete=false;data.runs_total=205;await route.fulfill({response,json:data});};
  await page.route(pattern,handler);try{await page.click('#policy-refresh');await page.waitForFunction(()=>document.querySelector('#policy-evidence')?.textContent.includes('전체 205개 실행으로 요약'));assert.ok((await page.locator('#policy-evidence').textContent()).includes('최근 6개'));}finally{await page.unroute(pattern,handler);}
 });
 await step('이전 서버: 증빙 API 미지원이면 그 사실을 표시',async()=>{
  const pattern='**/api/execution/task-evidence?*',handler=route=>route.fulfill({status:404,json:{error:'Not found'}});await page.route(pattern,handler);
  try{await page.click('#policy-refresh');await page.waitForFunction(()=>document.querySelector('#policy-evidence')?.textContent.includes('서버 업데이트 후'));assert.equal(await page.locator('.policy-evidence-summary .done').count(),0);}finally{await page.unroute(pattern,handler);}
 });
 await step('응답 경합: 이전 새로고침 응답으로 최신 증빙을 덮지 않음',async()=>{
  const pattern='**/api/execution/task-evidence?*';let release,arrived,caught=false;const held=new Promise(r=>release=r),seen=new Promise(r=>arrived=r);
  const handler=async route=>{if(caught)return route.continue();caught=true;const response=await route.fetch(),data=await response.json();data.summary.policy_consistent=false;arrived();await held;await route.fulfill({response,json:data});};
  await page.route(pattern,handler);try{await page.click('#policy-refresh');await seen;await page.click('#policy-refresh');await page.waitForFunction(()=>document.querySelector('.policy-evidence-summary')?.textContent.includes('규칙 고정기록 일치'));release();await page.waitForTimeout(200);assert.ok((await page.locator('.policy-evidence-summary').textContent()).includes('규칙 고정기록 일치'));}finally{release();await page.unroute(pattern,handler);}
 });
 await step('반응형·본문 안전성·원본 보존',async()=>{
  await page.locator('.policy-run-evidence summary').click();
  for(const [width,height] of [[1366,768],[1440,900],[2560,1440]]){await page.setViewportSize({width,height});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));await page.evaluate(()=>scrollTo(0,0));await page.screenshot({path:path.join(out,'task-rules-'+width+'.png'),fullPage:true});await page.locator('#policy-current').scrollIntoViewIfNeeded();await page.screenshot({path:path.join(out,'task-rules-viewport-'+width+'.png')});}
  assert.equal(fs.readFileSync(path.join(temp,'project','app.py'),'utf8'),'ANSWER=0\n');assert.deepEqual(errors,[]);
 });
 fs.writeFileSync(path.join(out,'evidence.json'),JSON.stringify(evidence,null,2));
}catch(error){results.push({name:'실행 중 오류',passed:false,error:error.message});console.error(error);process.exitCode=1;}
finally{if(browser)await browser.close();if(server&&server.exitCode===null){const done=once(server,'exit');server.kill('SIGTERM');await done;}fs.writeFileSync(path.join(out,'report.json'),JSON.stringify({actual_models:false,passed:results.filter(r=>r.passed).length,failed:results.filter(r=>!r.passed).length,results},null,2));fs.rmSync(temp,{recursive:true,force:true});}})();

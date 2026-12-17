// The "could not check" verdict on the real page: real handler, workflow engine and validation on a temporary
// database and project (scripts/workspace_qa_server.py) with a stand-in CLI. No model is called.
// Usage: node scripts/workspace_confirm_smoke.cjs [--shots]
const {chromium}=require('../.local/browser-tools/node_modules/playwright');
const {spawn,execFileSync}=require('node:child_process');const {once}=require('node:events');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'workspace-confirm-'));
const out=path.join(root,'.local','workspace-ui-qa','confirm');fs.mkdirSync(out,{recursive:true});
const shots=process.argv.includes('--shots');
const results=[];let server,browser,base,stderr='';
async function start(){let output='';server=spawn('python3',['-u',path.join(root,'scripts','workspace_qa_server.py'),temp],{cwd:root,stdio:['ignore','pipe','pipe']});server.stdout.on('data',b=>output+=b);server.stderr.on('data',b=>stderr+=b);for(let i=0;i<400&&!/READY/.test(output);i++){if(server.exitCode!==null)throw new Error('QA server exited: '+stderr);await new Promise(r=>setTimeout(r,50));}const port=/READY (\d+)/.exec(output);if(!port)throw new Error('QA server did not start: '+stderr);base='http://127.0.0.1:'+port[1];}
async function stop(){if(server&&server.exitCode===null){const ended=once(server,'exit');server.kill('SIGTERM');await ended;}}
async function step(name,fn){try{await fn();results.push(['pass',name]);console.log('pass  '+name);}catch(e){const text=e.message.replace(/\x1b\[[0-9;]*m/g,'').split('\n').slice(0,14);results.push(['FAIL',name,text.join('\n')]);console.log('FAIL  '+name+'\n      '+text.join('\n      '));}}
const id=()=>[...Array(32)].map(()=>Math.floor(Math.random()*16).toString(16)).join('');

(async()=>{try{
await start();
// The seeded stand-in approves everything; this one cannot open a browser while testing the first version.
for(const name of ['codex','claude']){const file=path.join(temp,'bin',name),text=fs.readFileSync(file,'utf8');
 // One short line per answer: Python 3.9 cannot read a very long source line with Korean text.
 const answers=[["True",{verdict:'unverified',summary:'코드에서 결함을 찾지 못했습니다.',findings:[],unverified:[{item:'<b>모바일</b> 390px 표시',reason:'브라우저를 실행할 수 없음',how:'휴대폰 폭으로 열어 보세요'},{item:'클립보드 복사',reason:'외부 앱 접근 불가',how:''}]}],
  ["'사소한 지적 작업' in prompt",{verdict:'fail',summary:'드문 입력만 남았습니다.',findings:[{title:'<b>드문</b> 입력 조합',file:'app.py:1',severity:'low',evidence:'직접 만든 입력에서만 어긋남',reproduction:'괄호를 겹쳐 입력'},{title:'표현 다듬기',file:'app.py:2',severity:'low',evidence:'문구가 짧음',reproduction:''}],unverified:[]}],
  ["'남은 지적 작업' in prompt",{verdict:'fail',summary:'이메일 처리가 남았습니다.',findings:[{title:'<i>이메일</i> 처리',file:'app.py:1',severity:'medium',evidence:'주소 일부가 지워짐',reproduction:'a@b.com 입력'}],unverified:[]}]];
 const changed=text.replace("if '--print' in sys.argv:",()=>"if '자동 협업 단계: test' in prompt and 'revised' not in pathlib.Path('app.py').read_text():\n"+answers.map(([when,value])=>" if "+when+":text="+JSON.stringify(JSON.stringify(value))+"\n").join('')+"if '--print' in sys.argv:");
 assert.notEqual(changed,text);fs.writeFileSync(file,changed);}
browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
const context=await browser.newContext({viewport:{width:1440,height:900},acceptDownloads:true}),page=await context.newPage(),errors=[];
page.setDefaultTimeout(15000);page.setDefaultNavigationTimeout(15000);
const watch=p=>{p.on('pageerror',e=>errors.push('pageerror: '+e.message));p.on('console',m=>{if(m.type()==='error'&&!/status of 40[0349]|api\/execution\/access/.test(m.text()))errors.push('console: '+m.text());});};watch(page);
const json=async(p,method='GET',body)=>page.evaluate(async([p,method,body])=>{const r=await fetch('/api/'+p,{method,headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});return {status:r.status,body:await r.json()};},[p,method,body]);
const ready=()=>page.waitForFunction(()=>document.querySelector('#connection')?.textContent.includes('연결됨'));
let task,flow;
const token=JSON.parse(fs.readFileSync(path.join(temp,'access.json'),'utf8')).token;
const current=async()=>(await json('execution/flows?task='+task.id)).body.flows.find(f=>f.id===flow);
const reach=async status=>{for(let i=0;i<300;i++){const state=await current();if(state.status===status)return state;if(!['running','waiting_capacity',status].includes(state.status))throw new Error('unexpected '+state.status+' '+state.error);await new Promise(r=>setTimeout(r,100));}throw new Error('timeout waiting for '+status);};
const send=async(button='#flow-check [type=submit]')=>{const [response]=await Promise.all([page.waitForResponse(r=>r.url().includes('/execution/flow-action/')),page.click(button)]);assert.equal(response.status(),200,await response.text());};
const begin=async(title,goal='ANSWER를 42로 바꾼다',stop='paused',form='#flow-check-form',retries=2)=>{
 const board=(await json('collaboration/projects')).body.projects.find(p=>p.name==='QA 프로젝트'),first=(await json('collaboration/tasks')).body.tasks[0],roles=(await json('collaboration/tasks/'+first.id)).body.roles;
 const made=await json('collaboration/tasks','POST',{id:id(),board_id:board.id,title,goal,roles});assert.equal(made.status,200,JSON.stringify(made.body));task=made.body;flow=id();
 const created=await json('execution/flows/'+task.id,'POST',{id:flow,revision:task.revision,validation:['python3','-m','unittest','test_app'],max_retries:retries});assert.equal(created.status,200,JSON.stringify(created.body));
 const planned=await reach('awaiting_plan');await json('execution/flow-action/'+flow,'POST',{action:'plan',revision:planned.plan_revision,text:planned.plan,approve:true});
 const state=await reach(stop);await page.goto(base+'/#task/'+task.id);await page.reload();await ready();if(stop==='paused')await page.waitForSelector(form);return state;};
await page.goto(base+'/#access='+token);await ready();
await step('확인 못 한 항목이 있으면 재구현 없이 멈추고 항목을 보여 줌',async()=>{
 const state=await begin('직접 확인 작업');
 assert.equal(state.retries,0);assert.equal(state.attempts.filter(a=>a.stage==='code').length,1);
 assert.match(await page.locator('#flow-callout').textContent(),/직접 확인해 주세요/);
 assert.equal(await page.locator('#flow-check .flow-question').count(),2);
 assert.match(await page.locator('#flow-check legend').first().textContent(),/<b>모바일<\/b> 390px 표시/);assert.equal(await page.locator('#flow-check legend b').count(),0);
 assert.equal(await page.locator('#flow-check input:checked').count(),0);                       // nothing is preselected
 if(shots)await page.screenshot({path:path.join(out,'check.png'),fullPage:true});
});
await step('모두 고르기 전이나 문제 메모가 없으면 보내지지 않음',async()=>{
 await page.click('#flow-check [type=submit]');
 await page.locator('#flow-check input[name=c0][value=ok]').check();await page.locator('#flow-check input[name=c1][value=problem]').check();
 await page.click('#flow-check [type=submit]');
 assert.equal(await page.locator('#flow-check-form').evaluate(f=>f.checkValidity()),false);
 assert.equal((await current()).status,'paused');
});
await step('고르는 중인 답은 자동 새로고침에 지워지지 않음',async()=>{
 await page.locator('#flow-check textarea').first().fill('390px에서 확인');await page.waitForTimeout(4500);
 assert.equal(await page.locator('#flow-check textarea').first().inputValue(),'390px에서 확인');
 assert.ok(await page.locator('#flow-check input[name=c0][value=ok]').isChecked());
});
await step('모두 이상 없으면 검수로 이어지고 변경 확인까지 도달함',async()=>{
 await page.locator('#flow-check input[name=c1][value=ok]').check();await send();
 const state=await reach('awaiting_approval');assert.equal(state.attempts.filter(a=>a.stage==='code').length,1);
 await page.waitForFunction(()=>document.querySelector('#flow-check').hidden);
 await page.goto(base+'/#task/'+task.id+'/review');await page.waitForFunction(()=>document.querySelector('#review-state')?.textContent.includes('2개 항목은 직접 확인'));
 assert.match(await page.locator('#flow-evidence').textContent(),/390px에서 확인/);
 if(shots)await page.screenshot({path:path.join(out,'review.png'),fullPage:true});
});
await step('문제가 있으면 메모가 구현 담당에게 전달되고 다시 검증함',async()=>{
 await begin('문제 발견 작업');
 await page.locator('#flow-check input[name=c0][value=ok]').check();await page.locator('#flow-check input[name=c1][value=problem]').check();
 await page.locator('#flow-check textarea').nth(1).fill('붙여넣으면 빈 값');await send();
 const state=await reach('awaiting_approval');
 assert.equal(state.attempts.filter(a=>a.stage==='code').length,2);assert.match(state.revisions[0].text,/클립보드 복사: 붙여넣으면 빈 값/);
});
await step('390px에서 가로로 넘치지 않음',async()=>{
 await begin('모바일 확인 작업');await page.setViewportSize({width:390,height:844});await page.waitForTimeout(300);
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 if(shots)await page.screenshot({path:path.join(out,'check-390.png'),fullPage:true});
});
await step('사소한 지적만 있으면 다시 구현하지 않고 변경 확인에서 보여 줌',async()=>{
 await page.setViewportSize({width:1440,height:900});
 const state=await begin('사소한 지적 확인','사소한 지적 작업: ANSWER를 42로 바꾼다','awaiting_approval');
 assert.equal(state.retries,0);assert.equal(state.attempts.filter(a=>a.stage==='code').length,1);
 await page.goto(base+'/#task/'+task.id+'/review');await page.waitForSelector('#flow-notes-form');
 assert.match(await page.locator('#review-state').textContent(),/남긴 AI 지적 2건/);assert.match(await page.locator('#flow-notes h3').textContent(),/2건/);assert.equal(await page.locator('#flow-notes input:checked').count(),0);
 assert.match(await page.locator('#flow-notes .check').first().textContent(),/<b>드문<\/b> 입력 조합 중요도 낮음 · app.py:1/);
 assert.ok(await page.locator('#flow-notes [type=submit]').isDisabled());
 if(shots)await page.screenshot({path:path.join(out,'notes.png'),fullPage:true});
 await page.setViewportSize({width:390,height:844});await page.waitForTimeout(300);assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 if(shots)await page.locator('#flow-notes').screenshot({path:path.join(out,'notes-390.png')});
 await page.setViewportSize({width:1440,height:900});
});
await step('고른 지적만 수정 요청에 채워지고 자동 새로고침에 지워지지 않으며 직접 보내야 전달됨',async()=>{
 await page.locator('#flow-notes input').first().check();await page.locator('#flow-notes details').first().evaluate(d=>{d.open=true;});await page.waitForTimeout(4500);
 assert.ok(await page.locator('#flow-notes input').first().isChecked());assert.ok(await page.locator('#flow-notes details').first().evaluate(d=>d.open));
 await page.click('#flow-notes [type=submit]');const text=await page.inputValue('#flow-feedback');
 assert.match(text,/<b>드문<\/b> 입력 조합 \(app\.py:1\)/);assert.match(text,/재현: 괄호를 겹쳐 입력/);assert.doesNotMatch(text,/표현 다듬기/);
 assert.equal((await current()).status,'awaiting_approval');assert.equal(await page.evaluate(()=>document.activeElement.id),'flow-feedback');
 await page.click('#flow-revise');await page.waitForFunction(()=>document.querySelector('#flow-notes').hidden);
 const state=await reach('awaiting_approval');assert.match(state.revisions[0].text,/드문/);assert.equal(state.attempts.filter(a=>a.stage==='code').length,2);
});
await step('재시도가 끝나면 남은 지적을 보여 주고 확인 표시를 해야 이대로 진행할 수 있음',async()=>{
 await page.setViewportSize({width:1440,height:900});
 await begin('남은 지적 확인','남은 지적 작업: ANSWER를 42로 바꾼다','paused','#flow-rejected-form',0);
 assert.match(await page.locator('#flow-callout').textContent(),/남은 지적을 어떻게 할지/);assert.match(await page.locator('#flow-rejected h3').textContent(),/1건/);
 assert.match(await page.locator('#flow-rejected .flow-question').textContent(),/<i>이메일<\/i> 처리 중요도 중간/);
 assert.equal(await page.locator('#flow-rejected input:checked').count(),0);assert.ok(await page.locator('#flow-resume-button').isVisible());
 if(shots)await page.screenshot({path:path.join(out,'rejected.png'),fullPage:true});
 await page.click('#flow-rejected [type=submit]');await page.waitForTimeout(300);assert.equal((await current()).status,'paused');
 await page.setViewportSize({width:390,height:844});await page.waitForTimeout(300);assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 if(shots)await page.locator('#flow-rejected').screenshot({path:path.join(out,'rejected-390.png')});
 await page.setViewportSize({width:1440,height:900});
});
await step('이대로 진행하면 다시 구현하지 않고 검수를 거쳐 변경 확인에 도달하며 결정이 표시됨',async()=>{
 await page.locator('#flow-rejected [name=ack]').check();await page.waitForTimeout(4500);assert.ok(await page.locator('#flow-rejected [name=ack]').isChecked());
 await send('#flow-rejected [type=submit]');const state=await reach('awaiting_approval');
 assert.deepEqual(state.attempts.map(a=>a.stage),['plan','code','validate','test','review']);
 await page.waitForFunction(()=>document.querySelector('#flow-rejected').hidden);
 await page.goto(base+'/#task/'+task.id+'/review');await page.waitForSelector('#flow-notes-form');assert.match(await page.locator('#flow-notes').textContent(),/중요도 중간 · app.py:1 · 그대로 두기로 결정함/);
});
await step('설정에서 알림을 켜고 시험하고 끌 수 있으며 새로 생긴 확인만 알림',async()=>{
 const shown=()=>{try{return fs.readFileSync(path.join(temp,'notifications.jsonl'),'utf8').trim().split('\n').map(JSON.parse);}catch{return [];}};
 await page.setViewportSize({width:1440,height:900});await page.goto(base+'/#settings/integrations');await page.waitForSelector('[data-action=notification-toggle]');
 assert.match(await page.locator('#notification-settings').textContent(),/꺼짐/);assert.equal(shown().length,0);
 await page.click('[data-action=notification-toggle]');await page.waitForSelector('[data-action=notification-test]');
 assert.deepEqual(shown().map(m=>m.title),['알림이 켜졌습니다']);
 await page.click('[data-action=notification-test]');await page.waitForFunction(()=>!document.querySelector('[data-action=notification-test]').disabled);
 for(let i=0;i<50&&shown().length<2;i++)await new Promise(r=>setTimeout(r,100));assert.equal(shown().length,2);
 const overview=await page.evaluate(async()=>(await (await fetch('/api/collaboration/projects')).json()).projects.find(p=>p.name==='QA 프로젝트'));
 const first=await page.evaluate(async()=>{const t=(await (await fetch('/api/collaboration/tasks')).json()).tasks[0];return (await (await fetch('/api/collaboration/tasks/'+t.id)).json()).roles;});
 const hex=()=>[...Array(32)].map(()=>Math.floor(Math.random()*16).toString(16)).join(''),post=(p,body)=>page.evaluate(async([p,body])=>(await (await fetch('/api/'+p,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(body)})).json()),[p,body]);
 const made=await post('collaboration/tasks',{id:hex(),board_id:overview.id,title:'알림 작업',goal:'ANSWER를 42로 바꾼다',roles:first});
 await post('execution/flows/'+made.id,{id:hex(),revision:made.revision,validation:['python3','-m','unittest','test_app'],max_retries:0});
 for(let i=0;i<150&&shown().length<3;i++)await new Promise(r=>setTimeout(r,100));
 assert.deepEqual(shown().slice(2).map(m=>[m.title,m.subtitle,m.page]),[['계획을 확인해 주세요','QA 프로젝트 · 알림 작업','task/'+made.id]]);
 if(process.argv.includes('--shots')){await page.waitForTimeout(3500);await page.screenshot({path:path.join(root,'.local','workspace-ui-qa','notifications.png'),fullPage:true});}
 await page.setViewportSize({width:390,height:844});await page.waitForTimeout(200);assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.click('[data-action=notification-toggle]');await page.waitForSelector('[data-action=notification-test]',{state:'detached'});
 assert.match(await page.locator('#notification-settings').textContent(),/꺼짐/);
});
await step('콘솔·페이지 오류 없음',async()=>{assert.equal(errors.join('\n'),'');});
}catch(e){results.push(['FAIL','실행 중단',e.message]);console.error(e);if(stderr)console.error(stderr.slice(-2000));}
finally{await browser?.close();await stop();fs.rmSync(temp,{recursive:true,force:true});
 const failed=results.filter(r=>r[0]!=='pass');fs.writeFileSync(path.join(out,'workspace-confirm-smoke.json'),JSON.stringify({ran_at:new Date().toISOString(),cli:'stand-in CLI, no model is called',passed:results.length-failed.length,failed:failed.length,results},null,1));
 console.log('\n'+(results.length-failed.length)+' passed, '+failed.length+' failed');process.exit(failed.length?1:0);}
})();

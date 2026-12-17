// The browser check on the real page: real handler, workflow engine and the installed Chrome on a temporary
// database and project (scripts/workspace_qa_server.py) with a stand-in CLI. No model is called.
// Usage: node scripts/workspace_browser_smoke.cjs [--shots]
const {chromium}=require('../.local/browser-tools/node_modules/playwright');
const {spawn,execFileSync}=require('node:child_process');const {once}=require('node:events');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'workspace-browser-'));
const out=path.join(root,'.local','workspace-ui-qa','browser');fs.mkdirSync(out,{recursive:true});
const shots=process.argv.includes('--shots');
const results=[];let server,browser,base,stderr='';
async function start(){let output='';server=spawn('python3',['-u',path.join(root,'scripts','workspace_qa_server.py'),temp],{cwd:root,stdio:['ignore','pipe','pipe']});server.stdout.on('data',b=>output+=b);server.stderr.on('data',b=>stderr+=b);for(let i=0;i<400&&!/READY/.test(output);i++){if(server.exitCode!==null)throw new Error('QA server exited: '+stderr);await new Promise(r=>setTimeout(r,50));}const port=/READY (\d+)/.exec(output);if(!port)throw new Error('QA server did not start: '+stderr);base='http://127.0.0.1:'+port[1];}
async function stop(){if(server&&server.exitCode===null){const ended=once(server,'exit');server.kill('SIGTERM');await ended;}}
async function step(name,fn){try{await fn();results.push(['pass',name]);console.log('pass  '+name);}catch(e){const text=e.message.replace(/\x1b\[[0-9;]*m/g,'').split('\n').slice(0,14);results.push(['FAIL',name,text.join('\n')]);console.log('FAIL  '+name+'\n      '+text.join('\n      '));}}
const id=()=>[...Array(32)].map(()=>Math.floor(Math.random()*16).toString(16)).join('');

(async()=>{try{
await start();
// The stand-in writes a page: broken the first time, fixed once it is told what the browser saw.
for(const name of ['codex','claude']){const file=path.join(temp,'bin',name),text=fs.readFileSync(file,'utf8');
 const changed=text.replace("if '--print' in sys.argv:",()=>"page='<!doctype html><meta charset=\"utf-8\"><meta name=\"viewport\" content=\"width=device-width\"><title>복사 화면</title><body style=\"font:20px sans-serif\"><h1>복사 화면</h1><div id=\"wide\" style=\"width:700px;background:#cde\">넓은 표</div><button onclick=\"this.after(1,2);navigator.clipboard.writeText(document.title)\">제목 복사</button><form onsubmit=\"event.preventDefault();this.after(this.n.value+&quot; 저장&quot;)\"><input name=\"n\" aria-label=\"이름\" placeholder=\"예: 지우\"><button>저장</button></form><div><button onclick=\"memo.hidden=false\">메모 쓰기</button></div><p id=\"memo\" hidden><input aria-label=\"메모\"><button>남기기</button></p><p><a href=\"index.html?list\">목록으로</a></p>'\nif '구현 담당' in prompt:pathlib.Path('index.html').write_text(page+('' if '스크립트 오류' in prompt else '<script>notDefined()</script>'))\nif '--print' in sys.argv:");
 assert.notEqual(changed,text);fs.writeFileSync(file,changed);}
browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
const context=await browser.newContext({viewport:{width:1440,height:900},acceptDownloads:true}),page=await context.newPage(),errors=[];
page.setDefaultTimeout(15000);page.setDefaultNavigationTimeout(15000);
const watch=p=>{p.on('pageerror',e=>errors.push('pageerror: '+e.message));p.on('console',m=>{if(m.type()==='error'&&!/status of 40[0349]|api\/execution\/access/.test(m.text()))errors.push('console: '+m.text());});};watch(page);
const json=async(p,method='GET',body)=>page.evaluate(async([p,method,body])=>{const r=await fetch('/api/'+p,{method,headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});return {status:r.status,body:await r.json()};},[p,method,body]);
const ready=()=>page.waitForFunction(()=>document.querySelector('#connection')?.textContent.includes('연결됨'));
let board,task,flow;
const token=JSON.parse(fs.readFileSync(path.join(temp,'access.json'),'utf8')).token;
const current=async()=>(await json('execution/flows?task='+task.id)).body.flows.find(f=>f.id===flow);
const reach=async status=>{for(let i=0;i<600;i++){const state=await current();if(state.status===status)return state;if(!['running','waiting_capacity',status].includes(state.status))throw new Error('unexpected '+state.status+' '+state.error);await new Promise(r=>setTimeout(r,100));}throw new Error('timeout waiting for '+status);};
await page.goto(base+'/#access='+token);await ready();
await step('프로젝트 검증 기준에 브라우저 확인을 저장하면 새로고침 뒤에도 유지됨',async()=>{
 board=(await json('collaboration/projects')).body.projects.find(p=>p.name==='QA 프로젝트');
 await page.goto(base+'/#project/'+board.id+'/verify');await page.waitForSelector('#verify-form [name=browser-on]');
 assert.equal(await page.locator('#verify-form .browser-fields').isVisible(),false);
 await page.locator('#verify-form [name=browser-on]').check();assert.ok(await page.locator('#verify-form .browser-fields').isVisible());
 await page.locator('#verify-form [name=browser-paths]').fill('index.html');await page.click('#verify-form [type=submit]');
 await page.waitForFunction(()=>document.querySelector('#verify-form .form-error')?.textContent.includes('/로 시작'));
 await page.locator('#verify-form [name=browser-paths]').fill('');await page.click('#verify-form [type=submit]');
 await page.waitForFunction(()=>document.querySelector('#verify-form')?.textContent.includes('저장된 프로젝트 기준'));
 await page.reload();await ready();await page.waitForSelector('#verify-form [name=browser-on]');assert.ok(await page.locator('#verify-form [name=browser-on]').isChecked());
 const saveClicks=async on=>{await page.locator('#verify-form [name=browser-clicks]').setChecked(on);await page.click('#verify-form [type=submit]');for(let i=0;i<50;i++){const b=(await json('collaboration/project-settings?board='+board.id)).body.browser;if((b.clicks!==false)===on)return;await new Promise(r=>setTimeout(r,100));}throw new Error('click setting was not saved');};
 assert.ok(await page.locator('#verify-form [name=browser-clicks]').isChecked());await saveClicks(false);
 await page.reload();await ready();await page.waitForSelector('#verify-form [name=browser-clicks]');assert.equal(await page.locator('#verify-form [name=browser-clicks]').isChecked(),false);await saveClicks(true);
 assert.deepEqual((await json('collaboration/project-settings?board='+board.id)).body.browser,{paths:[],command:null});
});
await step('새 자동 진행에 프로젝트 기본값이 채워지고 함께 시작됨',async()=>{
 const first=(await json('collaboration/tasks')).body.tasks[0],roles=(await json('collaboration/tasks/'+first.id)).body.roles;
 const made=await json('collaboration/tasks','POST',{id:id(),board_id:board.id,title:'화면 만들기',goal:'ANSWER를 42로 바꾸고 화면을 만든다',roles});task=made.body;
 await page.goto(base+'/#task/'+task.id);await page.waitForSelector('#flow-browser-on');assert.ok(await page.locator('#flow-browser-on').isChecked());
 if(shots)await page.screenshot({path:path.join(out,'setup.png'),fullPage:true});
 await page.locator('#flow-preset').selectOption('custom');await page.locator('#flow-validation').fill('["python3","-m","unittest","test_app"]');
 await page.click('#flow-start');await page.waitForFunction(()=>document.querySelector('#flow-setup').hidden);
 flow=(await json('execution/flows?task='+task.id)).body.flows[0].id;
 const planned=await reach('awaiting_plan');assert.deepEqual(planned.browser_check,{paths:[],command:null});
 await json('execution/flow-action/'+flow,'POST',{action:'plan',revision:planned.plan_revision,text:planned.plan,approve:true});
});
await step('스크립트 오류가 있는 화면은 구현으로 돌아가고 고친 뒤 AI 테스트로 넘어감',async()=>{
 const state=await reach('awaiting_approval');
 assert.deepEqual(state.attempts.map(a=>a.stage),['preparation','plan','code','validate','browser','code','validate','browser','test','review']);
 assert.equal(state.browser.passed,true);assert.equal(state.retries,1);
});
await step('변경·검증에 두 크기의 캡처와 참고 사항이 보임',async()=>{
 await page.goto(base+'/#task/'+task.id+'/review');await page.waitForSelector('.browser-page img');
 assert.equal(await page.locator('.browser-page').count(),2);
 await page.waitForFunction(()=>[...document.querySelectorAll('.browser-page img')].every(i=>{i.loading='eager';return i.complete&&i.naturalWidth>0;}));
 assert.deepEqual(await page.locator('.browser-page img').evaluateAll(list=>list.map(i=>i.naturalWidth)),[1440,390]);
 await page.locator('.browser-shot').nth(1).click();await page.waitForFunction(()=>document.querySelector('.image-viewer[open] img')?.naturalWidth===390);
 await page.click('.image-viewer [data-view=close]');await page.waitForFunction(()=>!document.querySelector('.image-viewer').open);
 assert.match(await page.locator('.browser-page').nth(1).textContent(),/가로로 \d+px 넘칩니다: div#wide/);
 if(shots)await page.screenshot({path:path.join(out,'review.png'),fullPage:true});
 const run=(await current()).browser.run_id;
 for(const name of ['report.json','../report.json','0-mobile.jpg%2F..%2Freport.json'])assert.equal((await json('execution/browser-shot?run='+run+'&name='+name).catch(()=>({status:400}))).status,400);
});
await step('버튼을 눌러 본 결과가 목록으로 보임',async()=>{
 const clicks=page.locator('.browser-clicks');assert.equal(await clicks.count(),1);
 assert.match(await clicks.locator('summary').textContent(),/눌러 본 결과 4개/);await clicks.locator('summary').click();
 assert.match(await clicks.locator('li').first().textContent(),/제목 복사복사한 내용 1줄, 5자: “복사 화면”/);
 if(shots)await page.screenshot({path:path.join(out,'clicks.png'),fullPage:true});
});
await step('키보드로 지나간 순서와 초점 표시, 움직임 줄이기 결과가 보임',async()=>{
 const keys=page.locator('.browser-keys');assert.equal(await keys.count(),1);
 assert.match(await keys.locator('summary').textContent(),/Tab 5곳 · 초점 모두 보임/);await keys.locator('summary').click();
 assert.match(await keys.textContent(),/제목 복사 Enter복사한 내용 1줄, 5자/);
 assert.match(await keys.textContent(),/누른 뒤의 Tab 순서메모 쓰기.*“메모” 입력란 → “남기기” 버튼 → “목록으로” 링크/);
 assert.match(await page.locator('.browser-page').first().textContent(),/움직임 줄이기: 처음부터 움직이는 요소가 없습니다/);
 if(shots)await page.screenshot({path:path.join(out,'keys.png'),fullPage:true});
});
await step('입력한 값과 보낸 결과가 보임',async()=>{
 const typing=page.locator('.browser-typing');assert.equal(await typing.count(),2);
 assert.match(await typing.nth(0).locator('summary').textContent(),/입력 확인 · 칸 1개 · 예시 값으로 보냄/);await typing.nth(0).locator('summary').click();
 assert.match(await typing.nth(1).locator('summary').textContent(),/“메모 쓰기” 버튼을 누른 뒤 나타난 칸 1개/);await typing.nth(1).locator('summary').click();
 assert.match(await typing.nth(0).textContent(),/이름 지우보낸 결과새로 보임: “지우 저장”.*공백만/);
 const src=await typing.locator('a').first().getAttribute('href');assert.equal((await page.request.get(base+src)).headers()['content-type'],'image/jpeg');
 if(shots)await page.screenshot({path:path.join(out,'typing.png'),fullPage:true});
});
await step('링크를 눌러 옮겨 간 곳이 보임',async()=>{
 const links=page.locator('.browser-links');assert.equal(await links.count(),1);
 assert.match(await links.locator('summary').textContent(),/링크 확인 · 1개/);await links.locator('summary').click();
 assert.match(await links.textContent(),/목록으로\/index\.html\?list 열림 복사 화면/);
 if(shots)await page.screenshot({path:path.join(out,'links.png'),fullPage:true});
});
await step('390px에서 가로로 넘치지 않음',async()=>{
 await page.setViewportSize({width:390,height:844});await page.waitForTimeout(300);
 assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 if(shots)await page.screenshot({path:path.join(out,'review-390.png'),fullPage:true});
});
await step('검증 결과가 통과와 테스트 0건을 구분해 보임',async()=>{
 await page.setViewportSize({width:1440,height:900});
 assert.match(await page.locator('#flow-evidence').textContent(),/프로그램 검증통과 · python3 -m unittest test_app/);
 await json('execution/flow-action/'+flow,'POST',{action:'cancel'});
 const roles=(await json('collaboration/tasks/'+task.id)).body.roles;
 task=(await json('collaboration/tasks','POST',{id:id(),board_id:board.id,title:'테스트 없는 작업',goal:'ANSWER를 42로 바꾼다',roles})).body;flow=id();
 assert.equal((await json('execution/flows/'+task.id,'POST',{id:flow,revision:task.revision,validation:['python3','-m','unittest','app'],max_retries:1})).status,200);
 const planned=await reach('awaiting_plan');await json('execution/flow-action/'+flow,'POST',{action:'plan',revision:planned.plan_revision,text:planned.plan,approve:true});
 const state=await reach('awaiting_approval');assert.equal(state.validation_result.result,'empty');assert.equal(state.retries,0);
 await page.goto(base+'/#task/'+task.id+'/review');await page.waitForFunction(()=>document.querySelector('#flow-evidence')?.textContent.includes('실행된 테스트 0건 · 통과로 세지 않음'));
 assert.match(await page.locator('#review-state').textContent(),/실행한 테스트는 0건/);
 if(shots)await page.screenshot({path:path.join(out,'no-tests.png'),fullPage:true});
});
await step('콘솔·페이지 오류 없음',async()=>{assert.equal(errors.join('\n'),'');});
}catch(e){results.push(['FAIL','실행 중단',e.message]);console.error(e);if(stderr)console.error(stderr.slice(-2000));}
finally{await browser?.close();await stop();fs.rmSync(temp,{recursive:true,force:true});
 const failed=results.filter(r=>r[0]!=='pass');fs.writeFileSync(path.join(out,'workspace-browser-smoke.json'),JSON.stringify({ran_at:new Date().toISOString(),cli:'stand-in CLI, no model is called',passed:results.length-failed.length,failed:failed.length,results},null,1));
 console.log('\n'+(results.length-failed.length)+' passed, '+failed.length+' failed');process.exit(failed.length?1:0);}
})();

// PM 보드 end-to-end check on the real page: real handler on a temporary database and project
// (scripts/workspace_qa_server.py). No model is called and no user project or database is touched.
// Usage: node scripts/workspace_pm_smoke.cjs [--shots]
const {chromium}=require('../.local/browser-tools/node_modules/playwright');
const {spawn}=require('node:child_process');const {once}=require('node:events');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'workspace-pm-'));
const out=path.join(root,'.local','workspace-ui-qa','pm');fs.mkdirSync(out,{recursive:true});
const shots=process.argv.includes('--shots');
const results=[];let server,browser,base,stderr='';
async function start(){let output='';server=spawn('python3',['-u',path.join(root,'scripts','workspace_qa_server.py'),temp,'research'],{cwd:root,stdio:['ignore','pipe','pipe']});server.stdout.on('data',b=>output+=b);server.stderr.on('data',b=>stderr+=b);for(let i=0;i<400&&!/READY/.test(output);i++){if(server.exitCode!==null)throw Error(stderr);await new Promise(r=>setTimeout(r,50));}const m=/READY (\d+) ([a-f0-9]+)/.exec(output);assert.ok(m,stderr);base='http://127.0.0.1:'+m[1];}
async function stop(){if(server&&server.exitCode===null){const ended=once(server,'exit');server.kill('SIGTERM');await ended;}}
async function step(name,fn){try{await fn();results.push(['pass',name]);console.log('pass  '+name);}catch(e){const text=e.message.replace(/\x1b\[[0-9;]*m/g,'').split('\n').slice(0,14);results.push(['FAIL',name,text.join('\n')]);console.log('FAIL  '+name+'\n      '+text.join('\n      '));}}
const id=()=>[...Array(32)].map(()=>Math.floor(Math.random()*16).toString(16)).join('');
(async()=>{try{
await start();browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
const context=await browser.newContext({viewport:{width:1440,height:900}}),page=await context.newPage(),errors=[];
page.setDefaultTimeout(15000);page.setDefaultNavigationTimeout(15000);
page.on('pageerror',e=>errors.push('pageerror: '+e.message));page.on('console',m=>{if(m.type()==='error'&&!/status of 40[0349]/.test(m.text()))errors.push('console: '+m.text());});
const json=async(p,method='GET',body)=>page.evaluate(async([p,method,body])=>{const r=await fetch('/api/'+p,{method,headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});return {status:r.status,body:await r.json()};},[p,method,body]);
const ready=()=>page.waitForFunction(()=>document.querySelector('#connection')?.textContent.includes('연결됨'));
const panel=()=>page.waitForSelector('#pm-panel .pm-overview');
const open=async()=>{await page.goto(base+'/#project/'+board.id+'/pm');await page.reload();await ready();await panel();};
const row=title=>page.locator('.pm-task',{has:page.locator('.pm-task-title a',{hasText:title})});
const saved=()=>page.waitForFunction(()=>document.querySelector('.pm-notice')?.textContent.includes('저장했습니다'));
let board,first,second,third;

await page.goto(base+'/');await ready();
await step('PM 화면 스크립트와 API가 제공됨',async()=>{
 assert.equal((await page.request.get(base+'/workspace-pm.js')).status(),200);
 board=(await json('collaboration/projects')).body.projects.find(p=>p.name==='QA 프로젝트');assert.ok(board);
 const view=await json('collaboration/pm?board='+board.id);assert.equal(view.status,200);
 first=view.body.tasks[0];assert.equal(view.body.tasks.length,1);assert.equal(first.state,'ready');
 const roles=(await json('collaboration/tasks/'+first.id)).body.roles;
 for(const title of ['결제 화면','영수증 발송']){const r=await json('collaboration/tasks','POST',{id:id(),board_id:board.id,title,goal:title+' 구현',roles});assert.equal(r.status,200,JSON.stringify(r.body));}
 const all=(await json('collaboration/pm?board='+board.id)).body.tasks;second=all.find(t=>t.title==='결제 화면');third=all.find(t=>t.title==='영수증 발송');
});
await step('프로젝트 화면에 PM 보드 탭이 있고 현재 상태를 보여 줌',async()=>{
 await page.goto(base+'/#project/'+board.id);await ready();
 await page.click('.tabs a[data-tab=pm]');await panel();
 assert.match(await page.locator('.pm-overview').textContent(),/진행률 0%.*완료 0 \/ 전체 3.*시작 가능 3/s);
 assert.equal(await page.locator('.pm-queue li').count(),3);
 assert.equal(await page.locator('.pm-task').count(),3);
 assert.match(await page.locator('.pm-report').textContent(),/# QA 프로젝트 진행 보고/);
 assert.equal(await page.locator('.pm-overview progress').getAttribute('value'),'0');
});
await step('사이드바 PM·리서치에서 프로젝트를 골라 PM 보드로 이동하고, 새 작업 화면이 안내함',async()=>{
 await page.goto(base+'/#home');await ready();await page.click('#nav a[data-route=pm]');
 await page.waitForFunction(()=>document.querySelector('h1')?.textContent==='PM·리서치');
 assert.ok((await page.locator('.project-card h2').allTextContents()).includes('QA 프로젝트'));
 assert.equal(await page.locator('.project-card',{hasText:'feature-a'}).count(),0);
 await page.locator('.project-card',{hasText:'QA 프로젝트'}).locator('.text-link').click();await panel();
 assert.equal(await page.evaluate(()=>location.hash),'#project/'+board.id+'/pm');
 assert.equal(await page.locator('#nav a.active').getAttribute('data-route'),'pm');
 await page.click('.heading [data-action=project-task]');await page.waitForSelector('#task-form');
 await page.click('#task-form a[href="/#pm"]');await page.waitForFunction(()=>location.hash==='#pm'&&!document.querySelector('#modal').open);
 await page.goto(base+'/#project/'+board.id+'/pm');await panel();
});
await step('에픽 추가: 빈 값은 저장되지 않고, 저장하면 카드가 생김',async()=>{
 await page.click('[data-pm=epic-new]');
 await page.click('[data-pm-epic] [type=submit]');
 assert.equal(await page.locator('.pm-epic[data-epic]').count(),0);
 await page.fill('[data-pm-epic] [name=title]','결제 출시');await page.fill('[data-pm-epic] [name=objective]','결제와 영수증을 출시한다');
 await page.click('[data-pm-epic] [type=submit]');await saved();
 assert.equal(await page.locator('.pm-epic[data-epic]').count(),1);
 assert.match(await page.locator('.pm-epic[data-epic]').textContent(),/결제 출시.*작업 없음.*완료 0\/0/s);
 assert.equal((await json('collaboration/pm?board='+board.id)).body.epics.length,1);
});
await step('작업 계획: 우선순위·에픽·선행 작업·사유 저장이 화면과 다음 순서에 반영됨',async()=>{
 await row('영수증 발송').locator('[data-pm=plan]').click();
 const form=page.locator('[data-pm-plan]');
 await form.locator('[name=priority]').selectOption('0');await form.locator('[name=epic]').selectOption({label:'결제 출시'});
 await form.locator('.check',{hasText:'결제 화면'}).locator('input').check();
 await form.locator('[name=reason]').fill('출시 일정이 당겨짐');await form.locator('[type=submit]').click();await saved();
 const receipt=row('영수증 발송');
 assert.match(await receipt.textContent(),/P0.*선행 대기: 결제 화면.*선행 대기/s);
 assert.equal(await page.locator('.pm-epic[data-epic] .pm-task').count(),1);
 const queue=await page.locator('.pm-queue li').allTextContents();
 assert.match(queue[0],/P0↑.*결제 화면.*P0 작업 「영수증 발송」의 선행 작업/s);
 assert.equal(queue.length,2);
 assert.match(await page.locator('.pm-overview').textContent(),/시작 가능 2.*선행 대기 1/s);
 const history=await page.locator('aside .card',{hasText:'계획 변경 이력'}).textContent();
 assert.match(history,/「영수증 발송」.*우선순위 P2 → P0.*에픽 「결제 출시」.*선행 작업 「결제 화면」.*사유: 출시 일정이 당겨짐/s);
 assert.match(await page.locator('.pm-report').textContent(),/- 영수증 발송 ← 결제 화면/);
});
await step('순환하는 선행 작업은 거부되고 입력한 양식이 유지됨',async()=>{
 await row('결제 화면').locator('[data-pm=plan]').click();
 const form=page.locator('[data-pm-plan]');
 await form.locator('.check',{hasText:'영수증 발송'}).locator('input').check();await form.locator('[type=submit]').click();
 await page.waitForFunction(()=>document.querySelector('[data-pm-plan] .form-error')?.textContent.includes('순환'));
 assert.ok(await form.locator('.check',{hasText:'영수증 발송'}).locator('input').isChecked());
 assert.ok(await form.locator('[type=submit]').isEnabled());
 await form.locator('[data-pm=cancel]').click();assert.equal(await page.locator('[data-pm-plan]').count(),0);
 assert.deepEqual((await json('collaboration/pm?board='+board.id)).body.tasks.find(t=>t.id===second.id).depends_on,[]);
});
await step('다른 창에서 먼저 바꾼 계획은 덮어쓰지 않고 최신 내용을 다시 보여 줌',async()=>{
 await row('결제 화면').locator('[data-pm=plan]').click();
 const r=await json('collaboration/pm/tasks/'+second.id,'POST',{revision:0,epic_id:null,priority:1,depends_on:[],reason:'다른 창'});assert.equal(r.status,200);
 const form=page.locator('[data-pm-plan]');await form.locator('[name=priority]').selectOption('3');await form.locator('[type=submit]').click();
 await page.waitForFunction(()=>document.querySelector('.pm-notice')?.textContent.includes('다른 창에서'));
 assert.equal(await page.locator('[data-pm-plan]').count(),0);
 assert.equal((await json('collaboration/pm?board='+board.id)).body.tasks.find(t=>t.id===second.id).priority,1);
});
await step('에픽 수정과 닫기',async()=>{
 await page.click('.pm-epic[data-epic] [data-pm=epic-edit]');
 await page.fill('[data-pm-epic] [name=title]','결제 1차 출시');await page.check('[data-pm-epic] [name=closed]');
 await page.click('[data-pm-epic] [type=submit]');await saved();
 assert.match(await page.locator('.pm-epic[data-epic]').textContent(),/결제 1차 출시.*닫음/s);
 await row('결제 화면').locator('[data-pm=plan]').click();
 assert.equal(await page.locator('[data-pm-plan] [name=epic] option',{hasText:'결제 1차 출시'}).count(),0);
 await page.click('[data-pm-plan] [data-pm=cancel]');
});
await step('새로고침해도 저장한 계획이 그대로이고 작업 화면으로 이동됨',async()=>{
 await open();
 assert.match(await row('영수증 발송').textContent(),/P0.*선행 대기: 결제 화면/s);
 if(shots)await page.screenshot({path:path.join(out,'pm-1440.png'),fullPage:true});
 await row('영수증 발송').locator('.pm-task-title a').click();
 await page.waitForFunction(id=>location.hash.startsWith('#task/'+id),third.id);
});
await step('리서치: 실행 권한이 없으면 시작되지 않고 이유를 알려 줌',async()=>{
 await open();await page.waitForSelector('#pm-research-form');
 assert.match(await page.locator('#pm-research-form').textContent(),/웹 검색을 허용/);
 assert.deepEqual(await page.locator('#pm-research-form [name=kind] option:not([disabled])').allTextContents(),['시장 규모']);
 await page.fill('#pm-research-form [name=topic]','한국 간편결제 시장');await page.click('#pm-research-form [type=submit]');
 await page.waitForFunction(()=>document.querySelector('#pm-research-form .form-error')?.textContent.includes('kanban open'));
 assert.equal((await json('execution/research?board='+board.id)).body.research.length,0);
 assert.equal(await page.inputValue('#pm-research-form [name=topic]'),'한국 간편결제 시장');
});
await step('리서치: 진행 중에는 중단할 수 있고 새 조사를 막음',async()=>{
 const token=JSON.parse(fs.readFileSync(path.join(temp,'access.json'),'utf8')).token;
 await page.goto(base+'/#access='+token);await ready();await open();await page.waitForSelector('#pm-research-form');
 fs.writeFileSync(path.join(temp,'research-slow'),'');
 await page.fill('#pm-research-form [name=topic]','느린 조사');await page.selectOption('#pm-research-form [name=tool]','codex');await page.click('#pm-research-form [type=submit]');
 await page.waitForSelector('.pm-research [data-pm=research-stop]');
 assert.ok(await page.locator('#pm-research-form [type=submit]').isDisabled());
 await page.click('.pm-research [data-pm=research-stop]');
 await page.waitForFunction(()=>document.querySelector('.pm-research')?.textContent.includes('중단됨'));
 fs.rmSync(path.join(temp,'research-slow'));
 await page.waitForFunction(()=>!document.querySelector('#pm-research-form [type=submit]').disabled);
});
await step('리서치: 중단된 조사를 모델·노력·시간 제한을 바꿔 이어서 마침',async()=>{
 const card=page.locator('.pm-research',{hasText:'느린 조사'});
 await card.locator('[data-pm=research-resume]').click();
 const form=card.locator('[data-pm-resume]');assert.match(await form.textContent(),/AI 도구는 바꿀 수 없고/);
 const models=await form.locator('[name=model] option').evaluateAll(list=>list.map(o=>o.value)),model=models[models.length-1];
 await form.locator('[name=model]').selectOption(model);
 const efforts=await form.locator('[name=effort] option').evaluateAll(list=>list.map(o=>o.value)),effort=efforts[0];
 await form.locator('[name=effort]').selectOption(effort);await form.locator('[name=minutes]').selectOption('120');
 await form.locator('[type=submit]').click();
 await page.waitForFunction(()=>[...document.querySelectorAll('.pm-research')].some(n=>n.textContent.includes('느린 조사')&&n.textContent.includes('완료')));
 const stored=(await json('execution/research?board='+board.id)).body.research.find(r=>r.topic==='느린 조사');
 assert.deepEqual([stored.status,stored.assignment,stored.limit_minutes,stored.resumed,stored.resumable],['succeeded',{tool:'codex',model,effort},120,1,false]);
 assert.equal(await card.locator('[data-pm=research-resume]').count(),0);
 const refused=await json('execution/research-resume','POST',{id:stored.id});assert.equal(refused.status,400);
});
await step('리서치: 완료되면 보고서·출처·사용량을 보여 줌',async()=>{
 await page.fill('#pm-research-form [name=topic]','한국 간편결제 시장');await page.selectOption('#pm-research-form [name=tool]','claude');
 const models=await page.locator('#pm-research-form [name=model] option').evaluateAll(list=>list.map(o=>({value:o.value,label:o.textContent})));
 const model=models.find(m=>m.value)||models[0];await page.selectOption('#pm-research-form [name=model]',model.value);
 const efforts=await page.locator('#pm-research-form [name=effort] option').evaluateAll(list=>list.map(o=>o.value));
 const effort=efforts[efforts.length-1];await page.selectOption('#pm-research-form [name=effort]',effort);
 assert.equal(await page.inputValue('#pm-research-form [name=topic]'),'한국 간편결제 시장');
 await page.click('#pm-research-form [type=submit]');
 await page.waitForFunction(()=>[...document.querySelectorAll('.pm-research')].some(n=>n.textContent.includes('한국 간편결제 시장')&&n.textContent.includes('완료')));
 const stored=(await json('execution/research?board='+board.id)).body.research.find(r=>r.topic==='한국 간편결제 시장');
 assert.deepEqual(stored.assignment,{tool:'claude',model:model.value,effort});
 const card=page.locator('.pm-research',{hasText:'한국 간편결제 시장'});
 assert.match(await card.textContent(),/시장 규모.*완료.*Claude Code · .*웹 조회 2회.*토큰 100 \(공급자 보고\)/s);
 assert.ok((await card.textContent()).includes(model.label));
 await card.locator('summary').click();
 const copy=card.locator('.pm-report-frame [data-pm=research-copy]'),frame=await card.locator('.pm-report-frame').boundingBox(),spot=await copy.boundingBox();
 assert.ok(spot.x+spot.width>frame.x+frame.width-180&&spot.y<frame.y+40,'복사 버튼이 보고서 우측 상단에 있어야 함');
 await context.grantPermissions(['clipboard-read','clipboard-write']);await copy.click();
 assert.match(await page.evaluate(()=>navigator.clipboard.readText()),/시장 규모 100억/);
 assert.match(await card.locator('.pm-report').textContent(),/시장 규모 100억/);
 assert.ok(!(await card.locator('.pm-report').textContent()).includes('```json'));
 const [download]=await Promise.all([page.waitForEvent('download'),card.locator('[data-pm=research-save]').click()]);
 assert.match(download.suggestedFilename(),/^\d{4}-\d{2}-\d{2}_\d{4}_시장-규모\.md$/);
 assert.match(fs.readFileSync(await download.path(),'utf8'),/^# 시장 규모 리서치 보고서[\s\S]*> 한국 간편결제 시장[\s\S]*시장 규모 100억/);
 const files=await card.locator('.pm-report-file code').allTextContents();assert.equal(files.length,2);assert.match(fs.readFileSync(files[0],'utf8'),/시장 규모 100억/);assert.ok(fs.readFileSync(files[1],'utf8').startsWith('<!doctype html>'));
 const links=card.locator('.pm-sources a');assert.deepEqual(await links.allTextContents(),['https://example.com/a','https://example.org/b']);
 assert.equal(await links.first().getAttribute('rel'),'noopener noreferrer');
 const seen=JSON.parse(fs.readFileSync(path.join(temp,'research-seen.json'),'utf8'));
 assert.match(seen.prompt,/한국 간편결제 시장/);assert.deepEqual(seen.files,[]);assert.ok(!seen.cwd.endsWith('/project'));
 assert.equal(await page.inputValue('#pm-research-form [name=topic]'),'');
});
await step('리서치 채택: 고친 초안대로 에픽·작업·선행 관계가 만들어짐',async()=>{
 const card=page.locator('.pm-research',{hasText:'한국 간편결제 시장'});
 await card.locator('[data-pm=adopt]').click();
 const form=page.locator('[data-pm-adopt]');
 assert.equal(await form.locator('[name=title]').inputValue(),'결제 출시');assert.equal(await form.locator('.pm-draft-task').count(),2);
 await form.locator('[name=title]').fill('간편결제 도입');await form.locator('.pm-draft-task').nth(0).locator('[name=task-title]').fill('결제 연동 조사');
 await form.locator('[type=submit]').click();
 await page.waitForFunction(()=>document.querySelector('.pm-notice')?.textContent.includes('채택'));
 const epic=page.locator('.pm-epic[data-epic]',{hasText:'간편결제 도입'});
 assert.equal(await epic.locator('.pm-task').count(),2);
 assert.match(await epic.textContent(),/결제 연동 조사.*영수증.*선행 대기: 결제 연동 조사/s);
 assert.match(await page.locator('.pm-research',{hasText:'한국 간편결제 시장'}).textContent(),/채택됨 → 에픽 「간편결제 도입」 · 작업 2개/);
 assert.equal(await page.locator('.pm-research',{hasText:'한국 간편결제 시장'}).locator('[data-pm=adopt]').count(),0);
 if(shots){await page.locator('.pm-research',{hasText:'한국 간편결제 시장'}).locator('summary').click();await page.screenshot({path:path.join(out,'pm-research-1440.png'),fullPage:true});}
});
await step('리서치 후속 대화: 완료된 조사에 이어서 질문하면 답이 아래에 쌓이고 HTML에도 들어감',async()=>{
 const card=page.locator('.pm-research',{hasText:'한국 간편결제 시장'}),form=card.locator('[data-pm-ask]');
 await form.locator('[name=question]').fill('2번 경쟁사 가격을 더 조사해줘');
 await page.waitForTimeout(3500);assert.equal(await form.locator('[name=question]').inputValue(),'2번 경쟁사 가격을 더 조사해줘','입력 중인 질문이 새로고침에 지워짐');
 await form.locator('[name=minutes]').selectOption('40');await form.locator('[type=submit]').click();
 await card.locator('.pm-turn pre.pm-report').waitFor({timeout:15000});
 assert.match(await card.locator('.pm-turn').textContent(),/질문 1.*2번 경쟁사 가격을 더 조사해줘.*웹 조회 \d+회/s);
 assert.equal(await card.locator('[data-pm-ask] [name=question]').inputValue(),'');
 assert.match(await card.locator('.pm-thread h4').textContent(),/후속 대화 · 1개/);
 const html=await page.evaluate(async id=>(await fetch('/api/execution/research-html?id='+id)).text(),await card.getAttribute('data-research'));
 assert.match(html,/후속 대화/);assert.match(html,/2번 경쟁사 가격을 더 조사해줘/);
 const link=card.locator('.pm-thread a.button',{hasText:'대화 HTML로 보기'});
 assert.match(await link.getAttribute('href'),/part=thread/);
 const alone=await page.evaluate(async href=>{const r=await fetch(href);return [r.status,await r.text()];},await link.getAttribute('href'));
 assert.equal(alone[0],200);assert.match(alone[1],/후속 대화 · 질문 1개/);assert.match(alone[1],/2번 경쟁사 가격을 더 조사해줘/);
 assert.equal(await card.locator('.pm-thread [data-pm=research-compose]').count(),1);
 assert.match(await card.locator('.pm-thread .pm-report-file').textContent(),/_후속대화\.html/);
 if(shots){fs.writeFileSync(path.join(out,'thread-page.html'),alone[1]);const view=await page.context().newPage();await view.goto('file://'+path.join(out,'thread-page.html'));await view.screenshot({path:path.join(out,'thread-page.png'),fullPage:true});await view.close();}
 if(shots)await card.screenshot({path:path.join(out,'pm-research-thread.png')});
});
await step('좁은 화면에서 가로로 넘치지 않음',async()=>{
 await page.setViewportSize({width:390,height:800});await open();
 await row('영수증 발송').locator('[data-pm=plan]').click();await page.waitForSelector('[data-pm-plan]');
 const overflow=await page.evaluate(()=>document.scrollingElement.scrollWidth-window.innerWidth);
 if(shots)await page.screenshot({path:path.join(out,'pm-390.png'),fullPage:true});
 assert.ok(overflow<=1,'가로 넘침 '+overflow+'px');
 await page.setViewportSize({width:1440,height:900});
});
await step('완료한 작업을 보관해도 진행률이 유지되고 보관됨으로 표시됨',async()=>{
 const seed=(await json('collaboration/tasks/'+third.id)).body;
 const made=(await json('collaboration/tasks','POST',{id:[...Array(32)].map(()=>Math.floor(Math.random()*16).toString(16)).join(''),board_id:seed.board_id,title:'반영한 작업',goal:'끝낸 일',roles:seed.roles})).body;
 const {execFileSync}=require('node:child_process'),database=execFileSync('find',[temp,'-name','*.sqlite3'],{encoding:'utf8'}).trim().split('\n')[0];
 execFileSync('python3',['-c',"import json,sqlite3,sys,uuid\ndb=sqlite3.connect(sys.argv[1],timeout=20)\ni=uuid.uuid4().hex\ndb.execute('INSERT INTO workspace_flows VALUES (?,?,?,?,?,?)',(i,sys.argv[2],'applied',json.dumps(dict(id=i,task_id=sys.argv[2],status='applied',stage='review')),'{}','2026-01-01T00:00:00+00:00'))\ndb.commit()",database,made.id]);
 const board=async()=>(await json('collaboration/pm?board='+seed.board_id)).body,before=(await board()).summary;
 assert.equal((await json('collaboration/tasks/'+made.id,'PATCH',{revision:made.revision,archived:true})).status,200);
 assert.deepEqual((await board()).summary,before);assert.ok(before.done>=1);
 await open();assert.match(await row('반영한 작업').textContent(),/완료.*보관됨/s);assert.equal(await row('반영한 작업').locator('[data-pm=plan]').count(),0);
 const cards=(await page.locator('.stat-grid .stat').allTextContents()).join(' | ');assert.match(cards,new RegExp('보관한 완료 1개 포함'+before.all+' '));assert.match(cards,new RegExp('완료'+before.done+'$'));
 await page.setViewportSize({width:390,height:800});assert.ok(await page.evaluate(()=>document.scrollingElement.scrollWidth<=innerWidth+1));await page.setViewportSize({width:1440,height:900});
 if(shots)await page.screenshot({path:path.join(out,'pm-archived.png'),fullPage:true});
});
await step('콘솔·페이지 오류 없음',async()=>{assert.equal(errors.join('\n'),'');});
}catch(e){results.push(['FAIL','실행 중단',e.message]);console.error(e);if(stderr)console.error(stderr.slice(-2000));}
finally{await browser?.close();await stop();fs.rmSync(temp,{recursive:true,force:true});
 const failed=results.filter(r=>r[0]!=='pass');fs.writeFileSync(path.join(out,'workspace-pm-smoke.json'),JSON.stringify({ran_at:new Date().toISOString(),cli:'no model is called',passed:results.length-failed.length,failed:failed.length,results},null,1));
 console.log('\n'+(results.length-failed.length)+' passed, '+failed.length+' failed');process.exit(failed.length?1:0);}
})();

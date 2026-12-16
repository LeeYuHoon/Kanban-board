// Isolated real HTTP/SQLite/browser checks. No agents, user logs, or installed server changes.
const {chromium}=require('../.local/browser-tools/node_modules/playwright');
const {spawn}=require('node:child_process');
const {once}=require('node:events');
const fs=require('node:fs');
const path=require('node:path');
const os=require('node:os');
const assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..');
const temp=fs.mkdtempSync(path.join(os.tmpdir(),'collaboration-qa-'));
const out=path.join(root,'.local','collaboration-qa');fs.mkdirSync(out,{recursive:true});
const code=`
import signal, sys
from kanban.store import Store
from kanban.server import Server, handler
from kanban import model_catalog, executions, workflows
from kanban.execution_auth import Access
model_catalog.claude_metadata = lambda: [{'value':'default','resolvedModel':'claude-opus-5-5','supportedEffortLevels':['low','medium','high','xhigh','max']}] + [{'value': name, 'resolvedModel': 'claude-'+name+'-5-5', 'displayName': name.title(), 'supportedEffortLevels': ['low','medium','high','xhigh','max']} for name in ('opus','sonnet','haiku')]
model_catalog.codex_metadata = lambda: [{'model': 'qa-codex', 'displayName': 'QA Codex', 'isDefault': True, 'supportedReasoningEfforts': [{'reasoningEffort': x} for x in ('low','medium','high')]}]
model_catalog.ollama_models = lambda: {'models': [model_catalog.model('', '모델 선택', ['medium']), model_catalog.model('qa-local', 'QA local', ['default'])], 'note': 'QA fixture'}
store=Store(sys.argv[1])
if not store.boards():
 board=store.create_board('QA project',sys.argv[2])
 store.create_card(board['id'],'QA history card','existing log preserved','codex')
seed=model_catalog.Catalog(store)
seed.refresh()
if seed.worker: seed.worker.join(2)
models=model_catalog.Catalog(store)
runner=executions.Manager(store,models);flows=workflows.Engine(store,runner);access=Access(store.path.parent/'access.json')
server=Server(('127.0.0.1',0),handler(store,models=models,runner=runner,flows=flows,access=access))
signal.signal(signal.SIGTERM,lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
print('READY '+str(server.server_address[1]),flush=True)
try: server.serve_forever()
except KeyboardInterrupt: pass
finally:
 flows.stop();runner.stop();models.stop()
 server.server_close()
`;
let server,browser,base,stderr='',restarting=false;
async function start(){let output='';server=spawn('python3',['-u','-c',code,path.join(temp,'qa.sqlite3'),temp],{cwd:root,env:{...process.env,CODEX_HOME:temp},stdio:['ignore','pipe','pipe']});server.stdout.on('data',b=>output+=b);server.stderr.on('data',b=>stderr+=b);for(let i=0;i<100&&!/READY (\d+)/.test(output);i++){if(server.exitCode!==null)throw Error(stderr);await new Promise(r=>setTimeout(r,50));}const port=/READY (\d+)/.exec(output)?.[1];assert.ok(port,stderr);base='http://127.0.0.1:'+port;}
async function stop(){if(server&&server.exitCode===null){const ended=once(server,'exit');server.kill('SIGTERM');await ended;}}
(async()=>{try{await start();browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});const context=await browser.newContext({viewport:{width:1440,height:1050},reducedMotion:'reduce'});const page=await context.newPage();const errors=[];page.on('pageerror',e=>errors.push(e.message));page.on('console',m=>{if(m.type()==='error'&&!(restarting&&/ERR_CONNECTION_REFUSED|ERR_EMPTY_RESPONSE|ERR_CONNECTION_RESET/.test(m.text()))&&!m.text().includes('409')&&!m.text().includes('503'))errors.push(m.text());});
await page.goto(base);await page.getByRole('heading',{name:'나의 작업실',exact:true}).waitFor();assert.equal(await page.locator('.task-card').count(),0);await page.screenshot({path:path.join(out,'home-empty.png')});
await page.locator('#nav [data-route=settings]').click();await page.locator('#defaults-form').waitFor();assert.equal(await page.getByLabel('설계 모델',{exact:true}).locator('option:checked').innerText(),'Opus 5.5 (기본)');assert.equal(await page.getByLabel('구현 모델',{exact:true}).locator('option:checked').innerText(),'QA Codex (기본)');assert.equal(await page.getByLabel('설계 추론 노력',{exact:true}).inputValue(),'medium');await page.getByLabel('설계 모델',{exact:true}).selectOption('claude-sonnet-5-5');await page.getByLabel('설계 추론 노력',{exact:true}).selectOption('high');await page.getByRole('button',{name:'기본 팀 저장',exact:true}).click();await page.waitForFunction(()=>document.querySelector('#defaults-form').dataset.revision==='1');await page.reload();await page.getByLabel('설계 모델',{exact:true}).waitFor();assert.equal(await page.getByLabel('설계 모델',{exact:true}).inputValue(),'claude-sonnet-5-5');assert.equal(await page.getByLabel('설계 추론 노력',{exact:true}).inputValue(),'high');await page.screenshot({path:path.join(out,'settings.png')});
await page.locator('#nav [data-route=home]').click();await page.locator('.home-create [data-action=new]').click();await page.locator('#task-form').waitFor();const goal=page.getByLabel('목표',{exact:true});await goal.fill('QA 협업 목표');await goal.press('End');await goal.press('Shift+Enter');await goal.press('x');assert.equal(await goal.inputValue(),'QA 협업 목표\nx');await goal.dispatchEvent('keydown',{key:'Enter',isComposing:true});assert.equal(await page.locator('#modal').evaluate(e=>e.open),true);assert.equal(await page.locator('#task-form').getAttribute('data-busy'),null);assert.equal(await page.getByLabel('검수 모델',{exact:true}).locator('option:checked').innerText(),'Opus 5.5 (기본)');assert.equal(await page.getByLabel('구현 모델',{exact:true}).locator('option:checked').innerText(),'QA Codex (기본)');assert.equal(await page.getByLabel('목표',{exact:true}).inputValue(),'QA 협업 목표\nx');assert.equal(await page.getByLabel('설계 모델',{exact:true}).inputValue(),'claude-sonnet-5-5');await page.getByLabel('작업 이름',{exact:true}).fill('QA <img src=x onerror=alert(1)>');await page.locator('.picker[data-picker=task] .picker-button').click();await page.locator('.picker-option').first().click();await page.getByLabel('구현 AI 도구',{exact:true}).selectOption('ollama');await page.getByLabel('구현 모델',{exact:true}).selectOption('qa-local');assert.ok(await page.getByLabel('구현 추론 노력',{exact:true}).isDisabled());assert.equal(await page.getByLabel('구현 추론 노력',{exact:true}).inputValue(),'default');await page.getByLabel('구현 AI 도구',{exact:true}).selectOption('codex');await page.getByLabel('구현 모델',{exact:true}).selectOption('qa-codex');assert.equal(await page.getByLabel('구현 추론 노력',{exact:true}).inputValue(),'medium');assert.deepEqual(await page.getByLabel('구현 추론 노력',{exact:true}).locator('option').evaluateAll(ns=>ns.map(n=>n.value)),['low','medium','high']);await page.screenshot({path:path.join(out,'new-task.png')});await page.getByRole('button',{name:'준비만 저장',exact:true}).click();await page.waitForFunction(()=>!document.querySelector('#modal').open);await page.locator('a.task-card').last().click();await page.waitForURL(/#task\//);await page.locator('.task-goal').waitFor({state:'attached'});assert.equal(await page.locator('h1 img').count(),0);assert.equal(await page.locator('.task-goal').textContent(),'QA 협업 목표\nx');await page.locator('.task-details summary').click();assert.ok((await page.locator('.assignments').innerText()).includes('QA Codex'));const taskHash=new URL(page.url()).hash;await page.screenshot({path:path.join(out,'task.png')});
await page.locator('#nav [data-route=settings]').click();await page.locator('#defaults-form').waitFor();assert.equal(await page.getByLabel('구현 모델',{exact:true}).inputValue(),'');await page.getByLabel('설계 모델',{exact:true}).selectOption('claude-opus-5-5');assert.equal(await page.getByLabel('설계 추론 노력',{exact:true}).inputValue(),'medium');await page.getByRole('button',{name:'기본 팀 저장',exact:true}).click();await page.waitForFunction(()=>document.querySelector('#defaults-form').dataset.revision==='2');await page.goto(base+'/'+taskHash);await page.locator('.task-details summary').click();await page.locator('.assignments').waitFor();assert.ok((await page.locator('.assignments').innerText()).includes('Sonnet 5.5'));assert.ok(!(await page.locator('.assignment.role-plan').innerText()).includes('Opus 5.5'));assert.ok((await page.locator('.assignment.role-plan').innerText()).includes('높음'));
await page.getByRole('button',{name:'목표·담당 수정',exact:true}).click();await page.getByLabel('목표',{exact:true}).fill('수정한 목표\n보존 확인');await page.getByRole('button',{name:'변경 저장',exact:true}).click();await page.waitForFunction(()=>document.querySelector('.task-goal')?.textContent==='수정한 목표\n보존 확인');await page.locator('[data-action=archive-task]').click();await page.waitForURL(/#archive$/);await page.locator('.archive-item [data-action=restore]').click();await page.waitForFunction(()=>!document.querySelector('.archive-item'));await page.goto(base+'/'+taskHash);await page.locator('[data-action=archive-task]').waitFor();
// A real process restart reloads the same DB, including archived/unarchived history.
restarting=true;await stop();await start();await page.goto(base+'/'+taskHash);restarting=false;await page.locator('.task-goal').waitFor({state:'attached'});assert.equal(await page.locator('.task-goal').textContent(),'수정한 목표\n보존 확인');assert.equal(await page.locator('.event').count(),4);
// Stale settings form fails closed and retains typed text.
await page.goto(base+'/#settings');await page.locator('#defaults-form').waitFor();const current=await (await context.request.get(base+'/api/collaboration/defaults')).json();await context.request.post(base+'/api/collaboration/defaults',{data:{roles:current.roles,revision:current.revision}});await page.getByLabel('설계 모델',{exact:true}).selectOption('claude-haiku-5-5');await page.getByRole('button',{name:'기본 팀 저장',exact:true}).click();await page.waitForFunction(()=>document.querySelector('#defaults-form .form-error')?.textContent.includes('다른 창'));assert.equal(await page.getByLabel('설계 모델',{exact:true}).inputValue(),'claude-haiku-5-5');
// Refresh changes only catalog metadata: unsaved model/effort and server defaults survive.
await page.goto(base+'/#settings');await page.locator('#defaults-form').waitFor();
await page.getByLabel('설계 모델',{exact:true}).selectOption('claude-haiku-5-5');
await page.getByLabel('설계 추론 노력',{exact:true}).selectOption('high');
const defaultsBeforeRefresh=await (await context.request.get(base+'/api/collaboration/defaults')).json();
await page.getByRole('button',{name:'모델 목록 새로고침',exact:true}).click();
await page.getByRole('button',{name:'모델 목록 새로고침',exact:true}).waitFor();
await page.waitForFunction(()=>!document.querySelector('[data-action="refresh-models"]').disabled);
assert.equal(await page.getByLabel('설계 모델',{exact:true}).inputValue(),'claude-haiku-5-5');
assert.equal(await page.getByLabel('설계 추론 노력',{exact:true}).inputValue(),'high');
assert.deepEqual(await (await context.request.get(base+'/api/collaboration/defaults')).json(),defaultsBeforeRefresh);
const catalogResponse=await (await context.request.get(base+'/api/collaboration/models')).json();
const refreshedCatalog=JSON.parse(JSON.stringify(catalogResponse));
refreshedCatalog.tools.claude.models=refreshedCatalog.tools.claude.models.filter(x=>x.value!=='claude-haiku-5-5');
refreshedCatalog.tools.codex.error='QA 연결 실패';refreshedCatalog.refreshing=false;
await page.route('**/api/collaboration/models/refresh',r=>r.fulfill({json:refreshedCatalog}));
await page.getByRole('button',{name:'모델 목록 새로고침',exact:true}).click();
await page.waitForFunction(()=>document.querySelector('.catalog-warning')?.textContent.includes('QA 연결 실패'));
assert.equal(await page.getByLabel('설계 모델',{exact:true}).inputValue(),'claude-haiku-5-5');
assert.ok((await page.getByLabel('설계 모델',{exact:true}).locator('option:checked').textContent()).includes('이전 저장값'));
assert.equal(await page.getByLabel('설계 추론 노력',{exact:true}).inputValue(),'high');
await page.unroute('**/api/collaboration/models/refresh');

// Failed save leaves a usable form, and no new task is invented in the list.
await page.goto(base);await page.locator('.home-create [data-action=new]').click();await page.getByLabel('작업 이름',{exact:true}).fill('retry-save');await page.getByLabel('목표',{exact:true}).fill('저장 실패 후 다시 시도');await page.locator('.picker[data-picker=task] .picker-button').click();await page.locator('.picker-option').first().click();await page.route('**/api/collaboration/tasks',r=>r.fulfill({status:503,contentType:'application/json',body:'{"error":"QA 저장 실패"}'}));await page.getByRole('button',{name:'준비만 저장',exact:true}).click();await page.waitForFunction(()=>document.querySelector('#task-error')?.textContent==='QA 저장 실패');assert.equal(await page.getByLabel('목표',{exact:true}).inputValue(),'저장 실패 후 다시 시도');await page.unroute('**/api/collaboration/tasks');await page.getByRole('button',{name:'준비만 저장',exact:true}).click();await page.waitForFunction(()=>!document.querySelector('#modal').open);await page.locator('a.task-card').last().click();await page.waitForURL(/#task\//);await page.locator('.task-goal').waitFor({state:'attached'});
// Project registration is shared with Kanban, even before saving the collaboration.
const kanbanTab=await context.newPage();await kanbanTab.goto(base+'/kanban');await kanbanTab.locator('#projects button').first().waitFor();await page.bringToFront();
// Project creation from the new-task form does not erase the goal.
await page.goto(base);await page.locator('.home-create [data-action=new]').click();await page.getByLabel('목표',{exact:true}).fill('프로젝트 추가 중 보존');await page.locator('[data-action=project-add][aria-controls]').click();const newFolder=path.join(temp,'new-project');fs.mkdirSync(newFolder);await page.getByLabel('새 프로젝트 이름',{exact:true}).fill('second project');await page.getByLabel('새 프로젝트 폴더',{exact:true}).fill(newFolder);await page.getByRole('button',{name:'프로젝트 등록',exact:true}).click();await page.waitForFunction(()=>document.querySelector('#project-fields').hidden);assert.equal(await page.getByLabel('목표',{exact:true}).inputValue(),'프로젝트 추가 중 보존');assert.ok((await page.locator('.picker[data-picker=task] .picker-label').textContent()).includes('second project'));await page.getByRole('button',{name:'취소',exact:true}).click();
await kanbanTab.bringToFront();await kanbanTab.getByRole('button',{name:/second project/}).waitFor();
const shared=(await (await context.request.get(base+'/api/state')).json()).boards.filter(b=>b.directory===fs.realpathSync(newFolder));
assert.equal(shared.length,1);assert.equal(shared[0].origin,'manual');
assert.equal(await kanbanTab.getByRole('button',{name:/second project/}).count(),1);
// A manually registered project must remain visible even if all its cards are child sessions.
await kanbanTab.route('**/api/state',async route=>{const body=await (await context.request.get(base+'/api/state')).json();body.cards.push({...body.cards[0],id:'child-fixture',board_id:shared[0].id,root_id:body.cards[0].id,home_board_id:body.cards[0].board_id});await route.fulfill({json:body});});
await kanbanTab.reload();await kanbanTab.getByRole('button',{name:/second project/}).waitFor();await kanbanTab.close();await page.bringToFront();
for(const width of [320,390,768,1100,1920]){await page.setViewportSize({width,height:900});for(const hash of ['', '#settings',taskHash]){await page.goto(base+'/'+hash);await page.waitForFunction(()=>document.querySelector('#connection').textContent.includes('연결됨'));assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),`overflow ${width} ${hash}`);if(hash===''){assert.equal(await page.locator('.prompt-dock,#home-goal').count(),0);assert.ok(await page.locator('.home-create [data-action=new]').isVisible());}if(width===390)await page.screenshot({path:path.join(out,'mobile-'+(hash===''?'home':hash==='#settings'?'settings':'task')+'.png'),fullPage:true});}}
await page.setViewportSize({width:1440,height:1050});await page.goto(base+'/kanban');await page.locator('.task').first().waitFor();assert.ok((await page.locator('#board').innerText()).includes('QA history card'));await page.screenshot({path:path.join(out,'kanban.png')});await page.getByRole('link',{name:'나의 작업실 홈',exact:true}).click();await page.getByRole('heading',{name:'나의 작업실',exact:true}).waitFor();await page.screenshot({path:path.join(out,'home-populated.png')});assert.deepEqual(errors,[]);console.log('PASS: catalog refresh/error/removed-model preserves unsaved selection, model/effort options, medium defaults, unsupported effort disabled, role persistence, task snapshots, IME/multiline, XSS, edit/archive/restore, server restart, conflict/retry, project creation, 15 responsive page checks, existing Kanban navigation; no JS/CSP errors.');
}finally{if(browser)await browser.close();await stop();fs.rmSync(temp,{recursive:true,force:true});}})().catch(e=>{console.error(e);console.error(stderr);process.exitCode=1});

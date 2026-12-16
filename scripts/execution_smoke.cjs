// Isolated browser + real supervisor + fake CLI. Never runs an AI or edits user projects.
const {chromium}=require('../.local/browser-tools/node_modules/playwright');
const {spawn}=require('node:child_process');const {once}=require('node:events');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'execution-browser-'));
const out=path.join(root,'.local','collaboration-qa');fs.mkdirSync(out,{recursive:true});
const code=`
import copy, os, signal, sys, uuid
from pathlib import Path
from tests.test_executions import FAKE
from kanban import collaboration as c, executions as r, model_catalog as m
from kanban.store import Store
from kanban.server import Server, handler
from kanban.execution_auth import Access
root=Path(sys.argv[1]);project=root/'project';project.mkdir(exist_ok=True)
bin=root/'bin';bin.mkdir(exist_ok=True)
for name in ('claude','codex'):
 p=bin/name;p.write_text('#!'+sys.executable+'\\n'+FAKE);p.chmod(0o700)
os.environ['PATH']=str(bin)+os.pathsep+os.environ['PATH']
if not (project/'input.txt').exists(): (project/'input.txt').write_text('original')
store=Store(root/'state'/'qa.sqlite3')
if not store.boards():
 board=store.create_board('QA project',str(project));roles=copy.deepcopy(c.DEFAULT_ROLES)
 for a in roles.values():a['model']='qa'
 task=c.create(store,dict(id=uuid.uuid4().hex,board_id=board['id'],title='AI 실행 확인',goal='EDIT',roles=roles))
else:task=c.listing(store)['tasks'][0]
m.claude_metadata=lambda:[{'value':'qa','resolvedModel':'qa','displayName':'QA Claude','supportedEffortLevels':['medium']}]
m.codex_metadata=lambda:[{'model':'qa','displayName':'QA Codex','supportedReasoningEfforts':[{'reasoningEffort':'medium'}]}]
m.ollama_models=lambda:{'models':[m.model('','모델 선택',['medium'])],'note':'QA'}
models=m.Catalog(store);models.refresh()
if models.worker:models.worker.join(3)
runner=r.Manager(store,models);access=Access(root/'access.json')
server=Server(('127.0.0.1',0),handler(store,models=models,runner=runner,access=access))
signal.signal(signal.SIGTERM,lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
print('READY '+str(server.server_address[1])+' '+task['id'],flush=True)
try:server.serve_forever()
except KeyboardInterrupt:pass
finally:runner.stop();models.stop();server.server_close()
`;
let server,browser,base,taskId,stderr='';
async function start(){let output='';server=spawn('python3',['-u','-c',code,temp],{cwd:root,stdio:['ignore','pipe','pipe']});server.stdout.on('data',b=>output+=b);server.stderr.on('data',b=>stderr+=b);for(let i=0;i<160&&!/READY/.test(output);i++){if(server.exitCode!==null)throw Error(stderr);await new Promise(r=>setTimeout(r,50));}const m=/READY (\d+) ([a-f0-9]+)/.exec(output);assert.ok(m,stderr);base='http://127.0.0.1:'+m[1];taskId=m[2];}
async function stop(){if(server&&server.exitCode===null){const ended=once(server,'exit');server.kill('SIGTERM');await ended;}}
(async()=>{try{
await start();browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
const context=await browser.newContext({viewport:{width:1440,height:1100}}),page=await context.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));
const taskURL=()=>base+'/#task/'+taskId+'/chat';
await page.goto(taskURL());await page.waitForFunction(()=>document.querySelector('#execution-access')?.textContent.includes('./kanban open'));assert.ok(await page.locator('#run-start').isDisabled());
async function authorize(){const capability=JSON.parse(fs.readFileSync(path.join(temp,'access.json'),'utf8'));await page.goto(base+'/#access='+capability.token);await page.waitForFunction(()=>location.hash==='#home');await page.goto(taskURL());await page.waitForFunction(()=>document.querySelector('#execution-access')?.textContent.includes('시작·중단'));}
await authorize();assert.ok((await context.cookies()).some(c=>c.name==='kanban_execution'&&c.httpOnly&&c.sameSite==='Strict'));
assert.equal(fs.existsSync(path.join(temp,'project','.git')),false);await page.locator('.tabs [data-tab="chat"]').click();await page.locator('#run-instruction').fill('추가 지시: result.txt에 결과를 저장해줘.');await page.locator('.tabs [data-tab="chat"]').click();await page.locator('#run-start').click();await page.waitForFunction(()=>document.querySelector('#run-status')?.textContent==='AI 응답 완료');assert.ok((await page.locator('#run-log').textContent()).includes('한글 <img'));assert.equal(await page.locator('#run-log img').count(),0);
assert.ok((await page.locator('#run-log').textContent()).includes('최초 커밋을 준비했습니다'));assert.ok(fs.existsSync(path.join(temp,'project','.git')));let list=await (await context.request.get(base+'/api/execution/runs?task='+taskId)).json();assert.equal(list.runs.length,1);assert.equal(fs.readFileSync(path.join(list.runs[0].workspace,'result.txt'),'utf8'),'isolated edit');assert.equal(fs.existsSync(path.join(temp,'project','result.txt')),false);
assert.ok(list.runs[0].instruction.includes('추가 지시'));await page.locator('#run-diff').click();await page.locator('#run-patch').waitFor();assert.ok((await page.locator('#run-patch').textContent()).includes('result.txt'));const id=list.runs[0].id;await page.reload();await page.waitForFunction(()=>document.querySelector('#run-status')?.textContent==='AI 응답 완료');assert.equal(await page.locator('#run-history').inputValue(),id);list=await (await context.request.get(base+'/api/execution/runs?task='+taskId)).json();assert.equal(list.runs.length,1);
await page.locator('.tabs [data-tab="chat"]').click();await page.locator('#execution-panel').scrollIntoViewIfNeeded();await page.screenshot({path:path.join(out,'execution-complete.png'),fullPage:true});
// Change the next goal while preserving the immutable previous run snapshot.
let task=await (await context.request.get(base+'/api/collaboration/tasks/'+taskId)).json();assert.ok((await context.request.patch(base+'/api/collaboration/tasks/'+taskId,{data:{revision:task.revision,title:task.title,goal:'WAIT',roles:task.roles}})).ok());
await page.reload();await page.locator('.tabs [data-tab="chat"]').click();await page.locator('#run-start').waitFor();await page.waitForFunction(()=>!document.querySelector('#run-start').disabled);await page.locator('.tabs [data-tab="chat"]').click();await page.getByLabel('작업 권한',{exact:true}).selectOption('read-only');await page.locator('.tabs [data-tab="chat"]').click();await page.locator('#run-start').click();await page.waitForFunction(()=>document.querySelector('#run-log')?.textContent.includes('CHILD:'));await page.waitForFunction(()=>document.querySelectorAll('.pipeline-node.active').length===1);await page.reload();await page.waitForFunction(()=>document.querySelector('#run-status')?.textContent==='AI 실행 중');assert.ok(await page.getByRole('button',{name:'목표·담당 수정',exact:true}).isDisabled());await page.locator('.tabs [data-tab="chat"]').click();await page.locator('#run-stop').click();await page.waitForFunction(()=>document.querySelector('#run-status')?.textContent==='중단됨');await page.waitForFunction(()=>document.querySelectorAll('.pipeline-node.active').length===0);
await page.waitForFunction(()=>!document.querySelector('#run-start').disabled);await page.locator('.tabs [data-tab="chat"]').click();await page.locator('#run-start').click();await page.waitForFunction(()=>document.querySelector('#run-status')?.textContent==='AI 실행 중');await stop();await start();await page.goto(taskURL());await page.waitForFunction(()=>document.querySelector('#run-status')?.textContent==='중단됨');await page.waitForFunction(()=>document.querySelector('#execution-access')?.textContent.includes('시작·중단')&&!document.querySelector('#run-start').disabled);list=await (await context.request.get(base+'/api/execution/runs?task='+taskId)).json();assert.equal(list.runs.length,3);
for(const width of [320,390,768,1440]){await page.setViewportSize({width,height:950});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'overflow '+width);}
// A question uses a read-only attempt, even with the edit mode selected.
await authorize();const prior=await (await context.request.get(base+'/api/collaboration/tasks/'+taskId)).json();
await context.request.patch(base+'/api/collaboration/tasks/'+taskId,{data:{revision:prior.revision,title:prior.title,goal:'질문에 답하세요',roles:prior.roles}});
await page.reload();await page.locator('.tabs [data-tab="chat"]').click();await page.locator('#run-instruction').fill('현재 프로젝트를 설명해줘.');await page.waitForFunction(()=>!document.querySelector('#run-question').disabled);
await page.locator('#run-question').click();await page.waitForFunction(()=>document.querySelector('#run-status')?.textContent==='AI 응답 완료');
list=await (await context.request.get(base+'/api/execution/runs?task='+taskId)).json();assert.equal(list.runs[0].mode,'read-only');assert.equal(list.runs[0].role,'plan');assert.ok(list.runs[0].instruction.includes('현재 프로젝트'));assert.equal(fs.existsSync(path.join(temp,'project','result.txt')),false);
await page.screenshot({path:path.join(out,'execution-stopped.png'),fullPage:true});assert.deepEqual(errors,[]);
console.log('PASS: automatic Git initialization and first commit visible in UI, launcher capability/cookie, explicit start, worktree isolation, escaped output, browser reload without duplicate execution, stop descendants, server restart without replay, 4 responsive widths.');
}finally{if(browser)await browser.close();await stop();fs.rmSync(temp,{recursive:true,force:true});}})().catch(e=>{console.error(e);console.error(stderr);process.exitCode=1});

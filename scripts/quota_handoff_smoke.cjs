// Isolated browser + real supervisor + fake CLI. Never runs an AI or edits user projects.
const {chromium}=require('../.local/browser-tools/node_modules/playwright');
const {spawn}=require('node:child_process');const {once}=require('node:events');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'execution-browser-'));
const out=path.join(root,'.local','collaboration-qa');fs.mkdirSync(out,{recursive:true});
const code=`
import copy, os, signal, sys, uuid
from pathlib import Path
from tests.test_workflows import FLOW_FAKE as FAKE
from kanban.workflows import Engine
from kanban import collaboration as c, executions as r, model_catalog as m
from kanban.store import Store
from kanban.server import Server, handler
from kanban.execution_auth import Access
root=Path(sys.argv[1]);project=root/'project';project.mkdir(exist_ok=True)
bin=root/'bin';bin.mkdir(exist_ok=True)
FAKE = 'import pathlib,json,sys\\nmarker=pathlib.Path('+repr(str(root/'quota-once'))+')\\nif "--version" not in sys.argv and "--help" not in sys.argv and not marker.exists():\\n marker.write_text("quota");print(json.dumps({"type":"turn.failed","error":{"code":"insufficient_quota"}}));sys.exit(1)\\n'+FAKE
for name in ('claude','codex'):
 p=bin/name;p.write_text('#!'+sys.executable+'\\n'+FAKE);p.chmod(0o700)
os.environ['PATH']=str(bin)+os.pathsep+os.environ['PATH']
if not (project/'.git').exists():
 for args in (('init',),('config','user.name','QA'),('config','user.email','qa@example.invalid')):r.git(project,*args)
 (project/'app.py').write_text('ANSWER=0\\n');(project/'test_app.py').write_text('import unittest\\nfrom app import ANSWER\\nclass Test(unittest.TestCase):\\n def test_answer(self):self.assertEqual(ANSWER,42)\\n');(project/'input.txt').write_text('original');r.git(project,'add','.');r.git(project,'commit','-m','fixture')
store=Store(root/'state'/'qa.sqlite3')
if not store.boards():
 board=store.create_board('QA project',str(project));roles=copy.deepcopy(c.DEFAULT_ROLES)
 for a in roles.values():a['model']='qa'
 roles={k:dict(tool='codex',model='qa',effort='medium') for k in c.ROLES}
 task=c.create(store,dict(id=uuid.uuid4().hex,board_id=board['id'],title='자동 협업 확인',goal='ANSWER를 42로 변경',roles=roles))
else:task=c.listing(store)['tasks'][0]
m.claude_metadata=lambda:[{'value':'qa','resolvedModel':'qa','displayName':'QA Claude','supportedEffortLevels':['medium']}]
m.codex_metadata=lambda:[{'model':'qa','displayName':'QA Codex','supportedReasoningEfforts':[{'reasoningEffort':'medium'}]}]
m.ollama_models=lambda:{'models':[m.model('','모델 선택',['medium'])],'note':'QA'}
models=m.Catalog(store);models.refresh()
if models.worker:models.worker.join(3)
runner=r.Manager(store,models);flows=Engine(store,runner);flows.start_polling();access=Access(root/'access.json')
server=Server(('127.0.0.1',0),handler(store,models=models,runner=runner,access=access,flows=flows))
signal.signal(signal.SIGTERM,lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
print('READY '+str(server.server_address[1])+' '+task['id'],flush=True)
try:server.serve_forever()
except KeyboardInterrupt:pass
finally:flows.stop();runner.stop();models.stop();server.server_close()
`;
let server,browser,base,taskId,stderr='';
async function start(){let output='';server=spawn('python3',['-u','-c',code,temp],{cwd:root,stdio:['ignore','pipe','pipe']});server.stdout.on('data',b=>output+=b);server.stderr.on('data',b=>stderr+=b);for(let i=0;i<160&&!/READY/.test(output);i++){if(server.exitCode!==null)throw Error(stderr);await new Promise(r=>setTimeout(r,50));}const m=/READY (\d+) ([a-f0-9]+)/.exec(output);assert.ok(m,stderr);base='http://127.0.0.1:'+m[1];taskId=m[2];}
async function stop(){if(server&&server.exitCode===null){const ended=once(server,'exit');server.kill('SIGTERM');await ended;}}
(async()=>{try{
await start();browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
const context=await browser.newContext({viewport:{width:1440,height:1100}}),page=await context.newPage(),errors=[];page.on('pageerror',e=>{errors.push(e.message);console.error('PAGE ERROR',e.message);});
const taskURL=()=>base+'/#task/'+taskId;
await page.goto(taskURL());await page.waitForFunction(()=>document.querySelector('#execution-access')?.textContent.includes('./kanban open'));assert.ok(await page.locator('#run-start').isDisabled());
async function authorize(){const capability=JSON.parse(fs.readFileSync(path.join(temp,'access.json'),'utf8'));await page.goto(base+'/#access='+capability.token);await page.waitForFunction(()=>location.hash==='#home');await page.goto(taskURL());await page.waitForFunction(()=>document.querySelector('#execution-access')?.textContent.includes('시작·중단'));}
await authorize();assert.ok((await context.cookies()).some(c=>c.name==='kanban_execution'&&c.httpOnly&&c.sameSite==='Strict'));
await page.waitForFunction(()=>!document.querySelector('#flow-start').disabled);
await page.locator('#flow-preset').selectOption('custom');await page.locator('#flow-validation').fill('["python3","-m","unittest","test_app"]');
await page.locator('#flow-start').click();await page.waitForFunction(()=>document.querySelector('#task-status')?.textContent.includes('담당 선택 필요')).catch(async e=>{console.error((await page.locator('body').innerText()).slice(0,5000));throw e;});
await page.getByLabel('설계 AI 도구',{exact:true}).selectOption('claude');await page.getByLabel('설계 모델',{exact:true}).selectOption('qa');
await page.locator('#flow-resume-button').click();await page.waitForFunction(()=>document.querySelector('#task-status')?.textContent==='계획 확인 필요',{},{timeout:30000});await page.locator('#flow-plan-approve').click();await page.waitForFunction(()=>document.querySelector('#task-status')?.textContent==='변경 확인 필요',{},{timeout:30000});
assert.equal(fs.readFileSync(path.join(temp,'project','app.py'),'utf8'),'ANSWER=0\n');
assert.ok(await page.locator('#run-start').isDisabled());
await page.reload();await page.waitForFunction(()=>document.querySelector('#task-status')?.textContent==='변경 확인 필요');
let list=await (await context.request.get(base+'/api/execution/runs?task='+taskId)).json();assert.deepEqual(list.runs.map(r=>r.role+':'+r.tool+':'+r.status).reverse(),['plan:codex:failed','plan:claude:succeeded','plan:claude:succeeded','code:codex:succeeded','test:validator:succeeded','test:codex:succeeded','review:codex:succeeded']);
await page.locator('.tabs [data-tab=review]').click();await page.locator('#flow-diff').click();await page.waitForFunction(()=>!document.querySelector('#flow-apply').disabled);
assert.ok((await page.locator('#flow-patch').textContent()).includes('ANSWER=42'));
await page.screenshot({path:path.join(out,'workflow-quota-review.png'),fullPage:true});
await page.locator('#flow-apply').click();await page.waitForFunction(()=>document.querySelector('#task-status')?.textContent==='반영 완료');
assert.equal(fs.readFileSync(path.join(temp,'project','app.py'),'utf8'),'ANSWER=42\n');
await page.goto(base+'/#settings/computers');await page.locator('#execution-capacity').waitFor();await page.locator('#execution-capacity').selectOption('2');const capacitySaved=page.waitForResponse(response=>response.url().endsWith('/api/execution/configuration')&&response.request().method()==='POST');await page.locator('#execution-capacity-save').click();assert.equal((await capacitySaved).status(),200);
assert.equal((await (await context.request.get(base+'/api/execution/configuration')).json()).parallelism,2);
await page.goto(taskURL());await page.locator('#task-status').waitFor();
for(const width of [320,390,768,1440]){await page.setViewportSize({width,height:950});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'overflow '+width);}
await page.screenshot({path:path.join(out,'execution-stopped.png'),fullPage:true});assert.deepEqual(errors,[]);
console.log('PASS: structured quota error, browser-selected Claude handoff, automatic five-stage workflow, real sandboxed validation, reload without replay, explicit diff/apply, original unchanged until approval, parallel setting and responsive layout.');
}finally{if(browser)await browser.close();await stop();fs.rmSync(temp,{recursive:true,force:true});}})().catch(e=>{console.error(e);console.error(stderr);process.exitCode=1});

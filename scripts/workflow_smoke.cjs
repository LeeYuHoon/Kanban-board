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
FAKE=FAKE.replace("questions=[],excluded=", "questions=[],tools=[dict(role='review',capability='answer-check',reason='Independent answer verification',required=True)],excluded=")
from kanban.workflows import Engine
from kanban import collaboration as c, executions as r, model_catalog as m
from kanban.store import Store
from kanban.server import Server, handler
from kanban.execution_auth import Access
root=Path(sys.argv[1]);project=root/'project';project.mkdir(exist_ok=True)
bin=root/'bin';bin.mkdir(exist_ok=True)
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
from kanban import tool_registry, capabilities
capabilities.host_version=lambda host:'1.0'
skill=root/'review-skill';skill.mkdir(exist_ok=True);(skill/'SKILL.md').write_text('Read app.py and verify ANSWER equals 42.')
release=tool_registry.register(store,dict(directory=str(skill),metadata=dict(name='answer-review',version='1.0',kind='skill',source='browser fixture',license='MIT',hosts=['codex'],capabilities=['answer-check'],permissions=['project.read'],dependencies=[],entrypoint=[])))
tool_registry.install(store,release['id'],True)
combo=dict(host='codex',host_version='1.0',model='qa',device='main',auth='configured',permissions=['project.read'])
for stage in ('metadata','connection','task'):capabilities.record(store,release['id'],combo,stage,'passed','fixture evidence')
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
await page.goto(taskURL());await page.waitForFunction(()=>document.querySelector('#execution-access')?.textContent.includes('./kanban open')).catch(async e=>{console.error((await page.locator('body').innerText()).slice(0,4000));throw e;});assert.ok(await page.locator('#run-start').isDisabled());
async function authorize(){const capability=JSON.parse(fs.readFileSync(path.join(temp,'access.json'),'utf8'));await page.goto(base+'/#access='+capability.token);await page.waitForFunction(()=>location.hash==='#home');await page.goto(taskURL());await page.waitForFunction(()=>document.querySelector('#execution-access')?.textContent.includes('시작·중단'));}
await authorize();assert.ok((await context.cookies()).some(c=>c.name==='kanban_execution'&&c.httpOnly&&c.sameSite==='Strict'));
await page.waitForFunction(()=>!document.querySelector('#flow-start').disabled);
await page.locator('#flow-preset').selectOption('custom');await page.locator('#flow-validation').fill('["python3","-m","unittest","test_app"]');
await page.locator('#flow-start').click();await page.waitForFunction(()=>document.querySelector('#task-status')?.textContent==='계획 확인 필요',{},{timeout:30000});assert.equal(await page.locator('.pipeline-node.active').count(),0);
const planText='1. ANSWER를 42로 구현한다.\n2. test_app을 통과하면 완료한다.';
await page.locator('#flow-plan-text').fill(planText);await page.locator('#flow-plan-save').click();await page.waitForFunction(()=>document.querySelector('#flow-plan-version')?.textContent.includes('버전 2'));
await page.reload();await page.waitForFunction(()=>document.querySelector('#task-status')?.textContent==='계획 확인 필요');assert.equal(await page.locator('#flow-plan-text').inputValue(),planText);
assert.equal((await (await context.request.get(base+'/api/execution/runs?task='+taskId)).json()).runs.length,2);
assert.ok((await page.locator('#flow-preparation').textContent()).includes('Implementation and QA'));
assert.ok((await page.locator('#flow-preparation').textContent()).includes('answer-review'));
for(const width of [390,768,1440]){await page.setViewportSize({width,height:1100});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));}
await page.screenshot({path:path.join(out,'preparation-live.png'),fullPage:true});
await page.locator('#flow-plan-approve').click();await page.waitForFunction(()=>document.querySelector('#task-status')?.textContent==='변경 확인 필요',{},{timeout:30000});
assert.equal(fs.readFileSync(path.join(temp,'project','app.py'),'utf8'),'ANSWER=0\n');
assert.ok(await page.locator('#run-start').isDisabled());
await page.reload();await page.waitForFunction(()=>document.querySelector('#task-status')?.textContent==='변경 확인 필요');
await page.waitForFunction(()=>document.querySelector('#flow-preparation')?.textContent.includes('\uc9c0\uce68 \uc804\ub2ec \ud655\uc778'));
let list=await (await context.request.get(base+'/api/execution/runs?task='+taskId)).json();assert.equal(list.runs.length,6);await page.waitForFunction(()=>document.querySelector('#run-history')?.value===document.querySelector('#run-history')?.options[0]?.value);assert.equal(await page.locator('.pipeline-node.active').count(),0);assert.ok((await page.locator('.pipeline-subtitle').textContent()).includes('변경 확인'));
await page.locator('.tabs [data-tab=review]').click();await page.locator('#flow-diff').click();await page.waitForFunction(()=>!document.querySelector('#flow-apply').disabled);
assert.ok((await page.locator('#flow-patch').textContent()).includes('ANSWER=42'));
await page.screenshot({path:path.join(out,'workflow-review.png'),fullPage:true});
await page.setViewportSize({width:390,height:844});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=document.documentElement.clientWidth),'review evidence must wrap');await page.setViewportSize({width:1440,height:1100});
await page.locator('#flow-apply').click();await page.waitForFunction(()=>document.querySelector('#task-status')?.textContent==='반영 완료');
assert.equal(fs.readFileSync(path.join(temp,'project','app.py'),'utf8'),'ANSWER=42\n');
await page.goto(base+'/#settings/computers');await page.locator('#execution-capacity').waitFor();await page.locator('#execution-capacity').selectOption('2');await Promise.all([page.waitForResponse(r=>r.url().endsWith('/api/execution/configuration')&&r.request().method()==='POST'),page.locator('#execution-capacity-save').click()]);await page.waitForFunction(()=>document.querySelector('#execution-capacity')?.value==='2');
assert.equal((await (await context.request.get(base+'/api/execution/configuration')).json()).parallelism,2);
await page.goto(taskURL());await page.locator('#task-status').waitFor();
for(const width of [320,390,768,1440]){await page.setViewportSize({width,height:950});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'overflow '+width);}
await page.screenshot({path:path.join(out,'execution-stopped.png'),fullPage:true});assert.deepEqual(errors,[]);
console.log('PASS: durable edited plan approval, no implementation before approval, current-run following, real-state pipeline, automatic preparation and five-stage workflow, real sandboxed validation, reload without replay, explicit diff/apply, original unchanged until approval, parallel setting and responsive layout.');
}finally{if(browser)await browser.close();await stop();fs.rmSync(temp,{recursive:true,force:true});}})().catch(e=>{console.error(e);console.error(stderr);process.exitCode=1});

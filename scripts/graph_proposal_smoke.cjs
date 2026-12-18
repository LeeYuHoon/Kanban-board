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
FAKE=FAKE.replace("roles=[dict(id='qa',name='Implementation and QA',reason='Small change',goal='Return 42 and verify',scope='app.py and existing tests',deliverable='Fix and test results',acceptance='test_app passes',stage='test',stages=['code','test'],depends_on=[])]","roles=[dict(id='api',name='Backend',reason='Answer logic',goal='Return 42',scope='app.py',deliverable='Updated app.py',acceptance='ANSWER is 42',stage='code',stages=['plan','code'],depends_on=[],files=['app.py']),dict(id='web',name='Frontend',reason='Label text',goal='Show label',scope='label.txt',deliverable='Updated label',acceptance='label updated',stage='code',stages=['code'],depends_on=['api'],files=['label.txt']),dict(id='docs',name='Docs',reason='Notes',goal='Document',scope='notes.md',deliverable='notes',acceptance='notes written',stage='code',stages=['code'],depends_on=[],files=['notes.md']),dict(id='qa',name='QA',reason='Verify',goal='Verify',scope='tests',deliverable='results',acceptance='tests pass',stage='test',stages=['test'],depends_on=['api'])]")
assert 'files=' in FAKE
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
from kanban.task_graph import Engine as Graphs
graphs=Graphs(store,runner,flows)
server=Server(('127.0.0.1',0),handler(store,models=models,runner=runner,access=access,flows=flows,graphs=graphs))
signal.signal(signal.SIGTERM,lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
print('READY '+str(server.server_address[1])+' '+task['id'],flush=True)
try:server.serve_forever()
except KeyboardInterrupt:pass
finally:graphs.stop();flows.stop();runner.stop();models.stop();server.server_close()
`;
let server,browser,base,taskId,stderr='';
async function start(){let output='';server=spawn('python3',['-u','-c',code,temp],{cwd:root,stdio:['ignore','pipe','pipe']});server.stdout.on('data',b=>output+=b);server.stderr.on('data',b=>stderr+=b);for(let i=0;i<160&&!/READY/.test(output);i++){if(server.exitCode!==null)throw Error(stderr);await new Promise(r=>setTimeout(r,50));}const m=/READY (\d+) ([a-f0-9]+)/.exec(output);assert.ok(m,stderr);base='http://127.0.0.1:'+m[1];taskId=m[2];}
async function stop(){if(server&&server.exitCode===null){const ended=once(server,'exit');server.kill('SIGTERM');await ended;}}
(async()=>{try{
await start();browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
const context=await browser.newContext({viewport:{width:1440,height:1100}}),page=await context.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));
const taskURL=()=>base+'/#task/'+taskId;
await page.goto(taskURL());await page.waitForFunction(()=>document.querySelector('#execution-access')?.textContent.includes('./kanban open'));
const capability=JSON.parse(fs.readFileSync(path.join(temp,'access.json'),'utf8'));
// The hash changes before the server sets the execution cookie.
const access=page.waitForResponse(r=>r.url()===base+'/api/execution/access'&&r.request().method()==='POST');
await page.goto(base+'/#access='+capability.token);
assert.ok((await access).ok());
await page.goto(taskURL());await page.waitForFunction(()=>document.querySelector('#execution-access')?.textContent.includes('시작·중단'));
await page.waitForFunction(()=>!document.querySelector('#flow-start').disabled);
await page.locator('#flow-preset').selectOption('custom');await page.locator('#flow-validation').fill('["python3","-m","unittest","test_app"]');
await page.locator('#flow-browser-on').check();
await page.locator('[name="browser-paths"]:visible').fill('/index.html');
await page.locator('#flow-start').click();await page.waitForFunction(()=>document.querySelector('#task-status')?.textContent==='계획 확인 필요',{},{timeout:30000});
// Proposal: overlapping-free scopes become three sub-tasks; Frontend waits for Backend.
await page.locator('.tabs [data-tab=graph]').click();await page.locator('#graph-propose').click();await page.waitForFunction(()=>document.querySelectorAll('.graph-proposal-nodes li').length===3);
const text=await page.locator('#graph-proposal').textContent();
assert.ok(text.includes('3개 구현 역할을 3개 하위 작업'),text);assert.ok(text.includes('동시 실행은 최대 2개'),text);assert.ok(text.includes('선행 Backend'),text);
const before=(await (await context.request.get(base+'/api/execution/runs?task='+taskId)).json()).runs;
assert.deepEqual(before.map(r=>r.role).sort(),['plan','plan']);
for(const width of [390,768,1440]){await page.setViewportSize({width,height:1100});assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'overflow '+width);}
await page.setViewportSize({width:1440,height:1100});
await page.locator('#graph-proposal').screenshot({path:path.join(out,'graph-proposal.png')});
await page.locator('[data-proposal-save]').click();await page.waitForFunction(()=>document.querySelector('#graph-list [data-graph]'));
const graphs=(await (await context.request.get(base+'/api/execution/graphs?task='+taskId)).json()).graphs;
assert.deepEqual(graphs[0].browser.paths,['/index.html']);
assert.match(await page.locator('#graph-list').textContent(),/Google Chrome · 검사 예정 · \/index.html/);
assert.equal(graphs.length,1);assert.equal(graphs[0].status,'ready');assert.equal(graphs[0].max_parallel,2);
assert.deepEqual(graphs[0].nodes.map(n=>n.files[0]),['app.py','label.txt','notes.md']);
assert.deepEqual(graphs[0].nodes[1].depends_on,[graphs[0].nodes[0].id]);
const flows=(await (await context.request.get(base+'/api/execution/flows?task='+taskId)).json()).flows;assert.equal(flows[0].status,'cancelled');
const after=(await (await context.request.get(base+'/api/execution/runs?task='+taskId)).json()).runs;assert.equal(after.length,before.length,'saving must not start runs');
assert.equal(fs.readFileSync(path.join(temp,'project','app.py'),'utf8'),'ANSWER=0\n');
// A second proposal after switching is informational only.
await page.locator('.tabs [data-tab=graph]').click();await page.locator('#graph-propose').click();await page.waitForFunction(()=>!document.querySelector('[data-proposal-save]')&&document.querySelector('.graph-proposal-body')?.textContent.length>0);
assert.deepEqual(errors,[]);
console.log('PASS: preparation roles with disjoint file scopes proposed as dependent sub-tasks, concurrency from DAG width, switch before implementation, no runs started, original unchanged, responsive.');
}catch(e){console.error(e);console.error(stderr);process.exitCode=1;}finally{if(browser)await browser.close();await stop();fs.rmSync(temp,{recursive:true,force:true});}})();

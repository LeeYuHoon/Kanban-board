// Browser -> Main -> actual subprocess RPC -> isolated Remote supervisor (fake model).
const {chromium}=require('../.local/browser-tools/node_modules/playwright');
const {spawn}=require('node:child_process');const {once}=require('node:events');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'remote-execution-browser-'));
const code=`
import copy,signal,sys
from pathlib import Path
from tests.test_remote_execution import RemoteExecutionTests
from kanban import executions as r,model_catalog as m
from kanban.workflows import Engine
from kanban.server import Server, handler
from kanban.execution_auth import Access
fixture=RemoteExecutionTests();fixture.setUp()
task=fixture.task('EDIT');fixture.gateway.revoke(fixture.device['id'])
real=fixture.manager.transport.rpc
def rpc(machine,request):
 with open(Path(sys.argv[1])/'ops.log','a') as log:log.write(request['op']+'\\n')
 return real(machine,request)
fixture.manager.transport.rpc=rpc
class Models:
 def snapshot(self):return {'tools':{t:dict(m.empty_tool(t),models=[m.model('qa','Remote QA '+t,['medium'])]) for t in m.NOTES},'effort_labels':m.EFFORT_LABELS,'refreshing':False,'storage_error':None}
 def get(self):return self.snapshot()
 def stop(self):pass
models=Models();fixture.service.models=models;fixture.service.runner.catalog=models
runner=r.Manager(fixture.main,models);flows=Engine(fixture.main,runner);fixture.gateway.start_polling();flows.start_polling()
access=Access(Path(sys.argv[1])/'access.json')
server=Server(('127.0.0.1',0),handler(fixture.main,remote=fixture.manager,models=models,runner=runner,access=access,gateway=fixture.gateway,flows=flows))
signal.signal(signal.SIGTERM,lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
print('READY '+str(server.server_address[1])+' '+task['id'],flush=True)
try:server.serve_forever()
except KeyboardInterrupt:pass
finally:flows.stop();fixture.gateway.stop();runner.stop();server.server_close();fixture.doCleanups()
`;
let server,browser,stderr='';
(async()=>{try{
let output='';server=spawn('python3',['-u','-c',code,temp],{cwd:root,stdio:['ignore','pipe','pipe']});server.stdout.on('data',b=>output+=b);server.stderr.on('data',b=>stderr+=b);
for(let i=0;i<200&&!output.includes('READY');i++){if(server.exitCode!==null)throw Error(stderr);await new Promise(r=>setTimeout(r,50));}
const m=/READY (\d+) ([a-f0-9]+)/.exec(output);assert.ok(m,stderr);const base='http://127.0.0.1:'+m[1],task=m[2];
browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});const context=await browser.newContext({viewport:{width:1440,height:1050}}),page=await context.newPage(),errors=[];page.on('pageerror',e=>errors.push(e.message));
await page.goto(base+'/#access='+JSON.parse(fs.readFileSync(path.join(temp,'access.json'))).token);await page.waitForFunction(()=>location.hash==='#home');
await page.goto(base+'/#settings/computers');await page.getByRole('button',{name:'이 Main의 실행 허용',exact:true}).click();await page.getByRole('button',{name:'실행 권한 해제',exact:true}).waitFor();
await page.getByLabel('원격 동시 실행').selectOption('2');await page.getByRole('button',{name:'적용',exact:true}).click();await page.getByRole('button',{name:'프로젝트 갱신',exact:true}).waitFor();
await page.goto(base+'/#task/'+task+'/chat');await page.waitForFunction(()=>!document.querySelector('#run-start')?.disabled);
assert.ok((await page.locator('#execution-panel .tag').first().textContent()).includes('Remote / home-macStudio'));
assert.ok((await page.locator('#run-model option:checked').textContent()).includes('Remote QA'));
await page.locator('#run-start').click();await page.waitForFunction(()=>document.querySelector('#run-status')?.textContent==='AI 응답 완료');
let data=await (await context.request.get(base+'/api/execution/runs?task='+task)).json();assert.equal(data.runs.length,1);assert.equal(data.runs[0].device_id,'a'.repeat(32));const workspace=data.runs[0].workspace;
await page.locator('#run-role').selectOption('code');await page.locator('#run-tool').selectOption('claude');await page.locator('#run-continue').click();await page.waitForFunction(()=>document.querySelector('#run-history')?.options.length===2&&document.querySelector('#run-status')?.textContent==='AI 응답 완료');
data=await (await context.request.get(base+'/api/execution/runs?task='+task)).json();assert.equal(data.runs[0].workspace,workspace);assert.equal(data.runs[0].tool,'claude');
await page.reload();await page.waitForFunction(()=>document.querySelector('#run-history')?.options.length===2);assert.equal((await (await context.request.get(base+'/api/execution/runs?task='+task)).json()).runs.length,2);
// A pasted image larger than an ordinary request travels ahead of the instruction that names it, once.
const ops=()=>fs.readFileSync(path.join(temp,'ops.log'),'utf8').trim().split('\n'),images=()=>ops().filter(op=>op==='execution-image').length;assert.equal(images(),0);
const size=await page.evaluate(async()=>{const c=document.createElement('canvas');c.width=c.height=400;const g=c.getContext('2d'),d=g.createImageData(400,400);for(let i=0;i<d.data.length;i++)d.data[i]=i%4===3?255:Math.random()*256;g.putImageData(d,0,0);const blob=await new Promise(r=>c.toBlob(r,'image/png')),data=new DataTransfer(),area=document.querySelector('#run-instruction');data.items.add(new File([blob],'image.png',{type:'image/png'}));area.focus();area.dispatchEvent(new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true}));return blob.size;});assert.ok(size>262144);
await page.waitForFunction(()=>document.querySelector('.text-images canvas'));const instruction=await page.locator('#run-instruction').inputValue();
for(const count of [3,4]){if(count===4)await page.locator('#run-instruction').fill(instruction);await page.locator('#run-question').click();await page.waitForFunction(count=>document.querySelector('#run-history')?.options.length===count&&document.querySelector('#run-status')?.textContent==='AI 응답 완료',count);assert.equal(images(),1);}
assert.ok(ops().indexOf('execution-image')<ops().lastIndexOf('execution-start'));await page.waitForFunction(()=>document.querySelector('#run-request img')?.naturalWidth===400);
await page.screenshot({path:path.join(root,'.local/collaboration-qa/remote-execution.png'),fullPage:true});
await page.goto(base+'/#settings/computers');await page.getByRole('button',{name:'실행 권한 해제',exact:true}).click();await page.getByRole('button',{name:'이 Main의 실행 허용',exact:true}).waitFor();
assert.deepEqual(errors,[]);console.log('PASS: browser remote grant/revoke, parallel config, remote model labels, remote execution, cross-tool same-worktree handoff, pasted image sent once and reconnect without duplicate.');
}finally{if(browser)await browser.close();if(server&&server.exitCode===null){const end=once(server,'exit');server.kill('SIGTERM');await end;}fs.rmSync(temp,{recursive:true,force:true});}})().catch(e=>{console.error(e);console.error(stderr);process.exitCode=1;});

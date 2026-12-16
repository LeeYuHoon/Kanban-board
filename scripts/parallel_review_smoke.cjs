// Real local HTTP/UI and SQLite, isolated project, no model invocation.
const {chromium}=require('../.local/browser-tools/node_modules/playwright');
const {spawn}=require('node:child_process');const {once}=require('node:events');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'policy-browser-'));
const code=`
import sys,signal
from pathlib import Path
from kanban.store import Store
from kanban.server import Server, handler
from kanban.execution_auth import Access
from kanban import model_catalog as m, executions as r, collaboration as c, workflows, task_graph, discovery, capabilities, candidate_assessment, candidate_artifacts
import uuid
root=Path(sys.argv[1]);project=root/'project';project.mkdir()
(project/'AGENTS.md').write_text('모든 변경에 테스트 실행')
(project/'CLAUDE.md').write_text('작은 변경은 테스트 생략')
store=Store(root/'db.sqlite3');board=store.create_board('규칙 QA',str(project))
m.claude_metadata=lambda:[];m.codex_metadata=lambda:[];m.ollama_models=lambda:{'models':[],'note':'QA'}
models=m.Catalog(store);models.refresh()
if models.worker:models.worker.join(3)
runner=r.Manager(store,models);access=Access(root/'access.json')
flows=workflows.Engine(store,runner);graphs=task_graph.Engine(store,runner,flows)
task=c.create(store,dict(id=uuid.uuid4().hex,board_id=board['id'],title='통합 화면 QA',goal='작은 변경 확인',roles=c.DEFAULT_ROLES))
capabilities.host_version=lambda host:'0.167.0'
def assessment_request(path,body):
 if path=='/api/show':return {}
 __import__('time').sleep(16)
 return dict(done=True,message=dict(content='{"relevant":true,"reason":"Keyboard fixture fits","risks":["Unverified"]}'),prompt_eval_count=100,eval_count=20)
candidate_assessment.ollama_worker.request=assessment_request
import io,zipfile
archive=io.BytesIO()
with zipfile.ZipFile(archive,'w') as bundle:
 bundle.writestr('tool-v1/SKILL.md','Review keyboard navigation.');bundle.writestr('tool-v1/LICENSE','MIT')
candidate_artifacts.download=lambda url:archive.getvalue()
discovery.fetch=lambda source:dict(status=200,data=[{'tag_name':'v1','body':'accessibility fixture <script>','html_url':'https://example.invalid/release'}],etag='qa',url='fixture')
server=Server(('127.0.0.1',0),handler(store,models=models,runner=runner,access=access,flows=flows,graphs=graphs))
signal.signal(signal.SIGTERM,lambda *_: (_ for _ in ()).throw(KeyboardInterrupt()))
print('READY '+str(server.server_address[1])+' '+board['id']+' '+task['id'],flush=True)
try:server.serve_forever()
except KeyboardInterrupt:pass
finally:graphs.stop();flows.stop();runner.stop();models.stop();server.server_close()
`;
(async()=>{let server,browser;try{
 let output='',errors='';server=spawn('python3',['-u','-c',code,temp],{cwd:root});server.stdout.on('data',b=>output+=b);server.stderr.on('data',b=>errors+=b);
 for(let i=0;i<200&&!output.includes('READY');i++){if(server.exitCode!==null)throw Error(errors);await new Promise(r=>setTimeout(r,50));}
 const match=/READY (\d+) (\S+) (\S+)/.exec(output);assert(match,errors);const base='http://127.0.0.1:'+match[1];
 browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 const context=await browser.newContext(),page=await context.newPage(),pageErrors=[];page.on('pageerror',e=>pageErrors.push(e.message));
 const denied=await context.request.post(base+'/api/execution/policy-preview',{data:{board_id:match[2]}});assert.equal(denied.status(),403);
 const access=JSON.parse(fs.readFileSync(path.join(temp,'access.json'),'utf8'));
 await page.goto(base+'/#access='+access.token);await page.waitForFunction(()=>location.hash==='#home');

 await page.goto(base+'/#settings');await page.locator('#defaults-form').waitFor();
 for(const role of ['test','review']){await page.locator('[data-role-add="'+role+'"]').click();assert.equal(await page.locator('.role-row[data-role="'+role+'"]').count(),2);}
 await page.locator('[name="review-1-tool"]').selectOption('codex');
 const saved=page.waitForResponse(r=>r.url().endsWith('/api/collaboration/defaults')&&r.request().method()==='POST');await page.locator('#defaults-form button[type="submit"]').click();assert.equal((await saved).status(),200);
 await page.reload();await page.locator('[name="review-1-tool"]').waitFor();assert.equal(await page.locator('[name="review-1-tool"]').inputValue(),'codex');
 const defaults=await(await context.request.get(base+'/api/collaboration/defaults')).json();assert.equal(defaults.roles.test.additional.length,1);assert.equal(defaults.roles.review.additional.length,1);
 for(let i=0;i<2;i++)await page.locator('[data-role-add="review"]').click();assert.equal(await page.locator('.role-row[data-role="review"]').count(),4);assert(await page.locator('[data-role-add="review"]').isDisabled());
 await page.locator('[data-role-group="review"] [data-role-remove="2"]').click();assert.equal(await page.locator('.role-row[data-role="review"]').count(),3);
 for(const width of [390,768,1440]){await page.setViewportSize({width,height:1000});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'overflow '+width);}
 const out=path.join(root,'.local/parallel-review-qa');fs.mkdirSync(out,{recursive:true});await page.screenshot({path:path.join(out,'team-live.png'),fullPage:true});
 await page.goto(require('url').pathToFileURL(path.join(root,'docs/workspace-ui.html')).href+'#team');await page.locator('#team-form').waitFor();
 for(const role of ['test','review']){await page.locator('[data-member-add="'+role+'"]').click();assert.equal(await page.locator('.role-row[data-role="'+role+'"]').count(),2);}
 await page.locator('[name="review-1-tool"]').selectOption('codex');await page.locator('#team-form button[type="submit"]').click();await page.reload();await page.locator('[name="review-1-tool"]').waitFor();assert.equal(await page.locator('[name="review-1-tool"]').inputValue(),'codex');
 await page.screenshot({path:path.join(out,'team-preview.png'),fullPage:true});
 await page.setViewportSize({width:390,height:844});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 assert.deepEqual(pageErrors,[]);console.log('PASS: multi-member team add/remove/max, per-member selection, durable defaults, responsive layout; no script errors');
}finally{if(browser)await browser.close();if(server&&server.exitCode===null){const done=once(server,'exit');server.kill('SIGTERM');await done;}fs.rmSync(temp,{recursive:true,force:true});}})().catch(e=>{console.error(e);process.exitCode=1;});

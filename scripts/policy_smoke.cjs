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
 await page.goto(base+'/#project/'+match[2]+'/method');await page.locator('#policy-import').click();await page.locator('#policy-approval').waitFor();
 assert((await page.locator('#policy-draft').innerText()).includes('호스트별 규칙 본문이 다릅니다'));
 await page.locator('#policy-approval textarea').fill('항상 관련 테스트를 실행하고 원본은 확인 후 반영합니다.');await page.locator('[name=ack]').check();await page.locator('#policy-approval button[type=submit]').click();await page.waitForFunction(()=>document.querySelector('#policy-current')?.textContent.includes('v1'));
 await page.reload();await page.waitForFunction(()=>document.querySelector('#policy-current')?.textContent.includes('v1'));
 const downloadReady=page.waitForEvent('download');await page.locator('#policy-download').click();const downloaded=await downloadReady;
 assert.equal(downloaded.suggestedFilename(),'commons.md');
 assert.equal(fs.readFileSync(await downloaded.path(),'utf8'),'항상 관련 테스트를 실행하고 원본은 확인 후 반영합니다.');
 for(const [width,height] of [[1366,768],[1440,900],[1920,1080],[2560,1440],[390,844]]){await page.setViewportSize({width,height});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));}
 assert.equal(fs.readFileSync(path.join(temp,'project','AGENTS.md'),'utf8'),'모든 변경에 테스트 실행');assert.equal(fs.existsSync(path.join(temp,'project','commons.md')),false);
 const toolDirectory=path.join(temp,'tool');fs.mkdirSync(toolDirectory);fs.writeFileSync(path.join(toolDirectory,'SKILL.md'),'Check keyboard focus and report findings.');
 await page.goto(base+'/#tools');await page.locator('summary').filter({hasText:'로컬 도구 버전 등록'}).click();
 const form=page.locator('#tool-register');
 for(const [key,value] of Object.entries({directory:toolDirectory,name:'keyboard-review',version:'1.0.0',source:'local QA fixture',license:'MIT',capabilities:'accessibility'}))await form.locator('[name="'+key+'"]').fill(value);
 await form.locator('button[type=submit]').click();await page.locator('[data-release]').waitFor();await page.locator('[data-tool-action=install]').click();await page.waitForFunction(()=>document.querySelector('[data-tool-action=install]')?.textContent==='끄기');
 await page.locator('summary').filter({hasText:'확인 조합 직접 지정'}).click();const combination=page.locator('#tool-combination');await combination.locator('[name=host]').selectOption('codex');await combination.locator('[name=host_version]').fill('0.167.0');await combination.locator('[name=model]').fill('qa');await combination.locator('[name=auth]').selectOption('configured');
 await page.locator('[data-tool-action=connection]').click();await page.waitForFunction(()=>document.querySelector('.tool-checks')?.textContent.includes('연결 · 확인됨'));assert((await page.locator('.tool-checks').innerText()).includes('대표 과제 · 미검증'));
 await combination.locator('[name=host]').selectOption('ollama');await page.locator('.tool-card summary').filter({hasText:'기술 정보'}).click();await page.locator('[data-tool-action=metadata]').click();await page.waitForFunction(()=>document.querySelector('.tool-checks')?.textContent.includes('설치 파일 · 미지원'));
 await page.setViewportSize({width:390,height:844});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 await page.locator('[data-tool-action=install]').click();await page.waitForFunction(()=>document.querySelector('[data-tool-action=install]')?.textContent==='켜기');
 await page.goto(base+'/#discovery');await page.locator('summary').filter({hasText:'탐색 출처 추가'}).click();const sourceForm=page.locator('#discovery-form');await sourceForm.locator('[name=target]').fill('example/tool');await sourceForm.locator('[name=keywords]').fill('accessibility');await sourceForm.locator('button[type=submit]').click();await page.locator('[data-discovery=run]').click();await page.waitForFunction(()=>document.querySelector('#discovery-candidates')?.textContent.includes('v1'));assert((await page.locator('#discovery-candidates').innerText()).includes('accessibility'));assert.equal(await page.locator('#discovery-candidates script').count(),0);
 await page.locator('summary').filter({hasText:'후보 분석 설정'}).click();await page.locator('#assessment-settings [name=goal]').fill('Review keyboard accessibility');
 await page.locator('[data-analysis-policy]').click();await page.waitForFunction(()=>document.querySelector('[data-analysis-policy]')?.textContent.includes('끄기'));await page.locator('[data-analysis-policy]').click();await page.waitForFunction(()=>document.querySelector('[data-analysis-policy]')?.textContent.includes('켜기'));
 await page.locator('[data-assess]').click();await page.waitForFunction(()=>document.querySelector('.assessment-result')?.textContent.includes('Keyboard fixture fits'));
 await page.locator('[data-stage]').click();await page.waitForFunction(()=>document.querySelector('.candidate-stage')?.textContent.includes('SHA256'));assert.equal(await page.locator('.candidate-stage script').count(),0);
 await page.goto(base+'/#task/'+match[3]+'/terminal');await page.locator('#terminal-open').click();await page.waitForFunction(()=>!document.querySelector('#terminal-input textarea').disabled);await page.locator('#terminal-input textarea').fill("printf 'BROWSER_TERMINAL_QA\\n'");await page.locator('#terminal-input button[type=submit]').click();await page.waitForFunction(()=>document.querySelector('#terminal-output')?.textContent.includes('BROWSER_TERMINAL_QA'));
 await page.reload();await page.waitForFunction(()=>document.querySelector('#terminal-output')?.textContent.includes('BROWSER_TERMINAL_QA'));await page.locator('#terminal-claim').click();await page.waitForFunction(()=>!document.querySelector('#terminal-close').disabled);await page.locator('#terminal-close').click();await page.waitForFunction(()=>document.querySelector('#terminal-panel [role=status]')?.textContent.includes('종료됨'));
 await page.locator('.tabs [data-tab=graph]').click();await page.locator('#graph-panel summary').click();for(let i=0;i<2;i++){const row=page.locator('[data-graph-node]').nth(i);await row.locator('[name=title]').fill('하위 작업 '+i);await row.locator('[name=goal]').fill('작업 '+i+' 구현');await row.locator('[name=files]').fill(i===0?'a.txt':'b.txt');}await page.locator('#graph-form > button[type=submit]').click();await page.locator('[data-graph-action=start]').waitFor();
 const post=async(route,data)=>page.evaluate(async({route,data})=>{const response=await fetch('/api/execution/'+route,{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});const value=await response.json();if(!response.ok)throw Error(JSON.stringify(value));return value;},{route,data});
 const trialReleases=[];
 for(const version of ['1','2']){
  const metadata={name:'paired-ui-fixture',version,kind:'skill',source:'local QA',license:'MIT',hosts:['codex'],capabilities:['review'],permissions:['project.read'],dependencies:[],entrypoint:[]};
  const release=await post('tool-register',{directory:toolDirectory,metadata});trialReleases.push(release);
  await post('tool-install',{release_id:release.id,enabled:true});
  await post('tool-check',{release_id:release.id,action:'connection',combination:{host:'codex',host_version:'0.167.0',model:'default',device:'main',auth:'configured',permissions:['project.read']}});
 }
 await page.goto(base+'/#evaluations');await page.locator('summary').filter({hasText:'동일 조건의 두 시험 준비'}).click();
 const trialForm=page.locator('#trial-form');await trialForm.locator('[name=task_id]').selectOption(match[3]);await trialForm.locator('[name=baseline_release]').selectOption(trialReleases[0].id);await trialForm.locator('[name=candidate_release]').selectOption(trialReleases[1].id);await trialForm.locator('[name=role]').selectOption('code');await trialForm.locator('button[type=submit]').click();
 await page.waitForFunction(()=>document.querySelectorAll('#trial-pairs a').length===2);
 const shots=path.join(root,'.local','expanded-ui-qa');fs.mkdirSync(shots,{recursive:true});
 for(const route of ['policies','tools','discovery','evaluations','task/'+match[3]]){await page.goto(base+'/#'+(route==='policies'?'project/'+match[2]+'/method':route.startsWith('task/')?route+'/graph':route));const selector=route.startsWith('task/')?'#graph-panel':'#'+({policies:'policy',tools:'tools',discovery:'discovery',evaluations:'evaluations'}[route])+'-panel';await page.locator(selector+' h2').first().waitFor();for(const [width,height] of [[1366,768],[1440,900],[1920,1080],[2560,1440],[390,844]]){await page.setViewportSize({width,height});assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth),'overflow '+route+' '+width);}await page.setViewportSize({width:1440,height:900});await page.locator(selector).screenshot({path:path.join(shots,route.startsWith('task/')?'graph.png':route+'.png')});}
 assert.deepEqual(pageErrors,[]);console.log('PASS: authenticated policy import, conflict review, approval, persistence, source preservation, five viewports; pinned tool registration/install/removal and unsupported host checks; discovery dedupe, budget opt-in, candidate assessment/staging, paired trial preparation, terminal reconnect, graph creation, five real routes and viewports.');
}finally{if(browser)await browser.close();if(server&&server.exitCode===null){const done=once(server,'exit');server.kill('SIGTERM');await done;}fs.rmSync(temp,{recursive:true,force:true});}})().catch(e=>{console.error(e);process.exitCode=1;});

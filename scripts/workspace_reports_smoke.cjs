// Decision questions and HTML reports on the real page: real handler on a temporary database and
// project (scripts/workspace_qa_server.py). No model is called and no user project or database is touched.
// Usage: node scripts/workspace_reports_smoke.cjs [--shots]
const {chromium}=require('../.local/browser-tools/node_modules/playwright');
const {spawn,execFileSync}=require('node:child_process');const {once}=require('node:events');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'workspace-reports-'));
const out=path.join(root,'.local','workspace-ui-qa','reports');fs.mkdirSync(out,{recursive:true});
const shots=process.argv.includes('--shots');
const results=[];let server,browser,base,stderr='';
async function start(){let output='';server=spawn('python3',['-u',path.join(root,'scripts','workspace_qa_server.py'),temp,'research'],{cwd:root,stdio:['ignore','pipe','pipe']});server.stdout.on('data',b=>output+=b);server.stderr.on('data',b=>stderr+=b);for(let i=0;i<400&&!/READY/.test(output);i++){if(server.exitCode!==null)throw new Error('QA server exited: '+stderr);await new Promise(r=>setTimeout(r,50));}const port=/READY (\d+)/.exec(output);if(!port)throw new Error('QA server did not start: '+stderr);base='http://127.0.0.1:'+port[1];}
async function stop(){if(server&&server.exitCode===null){const ended=once(server,'exit');server.kill('SIGTERM');await ended;}}
async function step(name,fn){try{await fn();results.push(['pass',name]);console.log('pass  '+name);}catch(e){const text=e.message.replace(/\x1b\[[0-9;]*m/g,'').split('\n').slice(0,14);results.push(['FAIL',name,text.join('\n')]);console.log('FAIL  '+name+'\n      '+text.join('\n      '));}}
const id=()=>[...Array(32)].map(()=>Math.floor(Math.random()*16).toString(16)).join('');
// A flow that finished preparation with two questions and is waiting for answers, written straight into the database.
const SEED=`
import json,sqlite3,sys
db=sqlite3.connect(sys.argv[1]);task=sys.argv[2];flow=sys.argv[3]
roles=json.loads(db.execute('SELECT roles FROM collaboration_tasks WHERE id=?',(task,)).fetchone()[0])
role=dict(id='qa',name='QA',reason='검증',goal='확인',scope='app.py',deliverable='결과',acceptance='통과',stage='test',stages=['test'],depends_on=[],assignment=roles['test'])
questions=[dict(question='저장소는 무엇을 쓸까요?',options=['SQLite','Postgres'],reason='배포 방식이 달라집니다.'),dict(question='<b>기한</b>은 언제인가요?',options=[],reason='')]
brief=dict(objective='결정 질문 확인',evidence=['app.py 확인'],questions=[q['question'] for q in questions],question_details=questions,excluded=[],tools=[],roles=[role],version=1,run_id='0'*32,created_at='2026-11-18T00:00:00+00:00',tool_selection={})
state=dict(max_seconds=1800,max_runs=12,failure_fingerprints=[],id=flow,task_id=task,revision=1,roles=roles,goal='목표',stage='plan',status='paused',questions_pending=True,validation=['python3','-m','unittest'],max_retries=0,retries=0,current_run=None,parent=None,root_run=None,attempts=[],error='AI가 설계 전에 확인을 요청한 질문이 있습니다. 답변한 뒤 진행하세요.',feedback='',plan_gate=True,plan_revision=0,plan_versions=[],preparation=brief,created_at='2026-11-18T00:00:00+00:00',updated_at='2026-11-18T00:00:00+00:00')
db.execute('INSERT INTO workspace_flows VALUES (?,?,?,?,?,?)',(flow,task,'paused',json.dumps(state,ensure_ascii=False),'{}',state['updated_at']));db.commit()
`;
(async()=>{try{
await start();browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
const context=await browser.newContext({viewport:{width:1440,height:900},acceptDownloads:true}),page=await context.newPage(),errors=[];
page.setDefaultTimeout(15000);page.setDefaultNavigationTimeout(15000);
const watch=p=>{p.on('pageerror',e=>errors.push('pageerror: '+e.message));p.on('console',m=>{if(m.type()==='error'&&!/status of 40[0349]|api\/execution\/access/.test(m.text()))errors.push('console: '+m.text());});};watch(page);
const json=async(p,method='GET',body)=>page.evaluate(async([p,method,body])=>{const r=await fetch('/api/'+p,{method,headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});return {status:r.status,body:await r.json()};},[p,method,body]);
const ready=()=>page.waitForFunction(()=>document.querySelector('#connection')?.textContent.includes('연결됨'));
let board,task,flow=id(),project;

const token=JSON.parse(fs.readFileSync(path.join(temp,'access.json'),'utf8')).token;
await page.goto(base+'/#access='+token);await ready();
await step('결정 질문이 있는 작업은 답을 기다리며 질문 양식을 보여 줌',async()=>{
 board=(await json('collaboration/projects')).body.projects.find(p=>p.name==='QA 프로젝트');assert.ok(board);project=board.directory||board.path;
 const first=(await json('collaboration/pm?board='+board.id)).body.tasks[0],roles=(await json('collaboration/tasks/'+first.id)).body.roles;
 const made=await json('collaboration/tasks','POST',{id:id(),board_id:board.id,title:'저장 기능',goal:'설정을 저장한다',roles});assert.equal(made.status,200,JSON.stringify(made.body));task=made.body;
 execFileSync('python3',['-c',SEED,path.join(temp,'state','qa.sqlite3'),task.id,flow]);
 await page.goto(base+'/#task/'+task.id);await page.reload();await ready();
 await page.waitForSelector('#flow-questions-form');
 assert.match(await page.locator('#flow-callout').textContent(),/결정 질문에 답해 주세요/);
 assert.equal(await page.locator('.flow-question').count(),2);
 assert.deepEqual(await page.locator('.flow-question').first().locator('input[type=radio]').evaluateAll(list=>list.map(i=>i.value)),['SQLite','Postgres','보류']);
 assert.match(await page.locator('.flow-question').nth(1).locator('legend').textContent(),/<b>기한<\/b>은 언제인가요\?/);   // shown as text, not markup
 assert.equal(await page.locator('.flow-question b').count(),0);
});
await step('답변 저장: 고른 답과 직접 입력이 그대로 저장되고 새로고침 뒤에도 보임',async()=>{
 await page.locator('.flow-question').first().locator('input[value=SQLite]').check();
 await page.locator('.flow-question').first().locator('textarea').fill('단일 파일로 충분');
 await page.locator('.flow-question').nth(1).locator('textarea').fill('이번 주 금요일');
 await page.fill('#flow-questions-form [name=extra]','외부 서비스는 쓰지 않기');
 await page.click('#flow-answers-save');
 await page.waitForFunction(()=>document.querySelector('#flow-questions')?.textContent.includes('마지막 저장'));
 const saved=(await json('execution/flows?task='+task.id)).body.flows[0];
 assert.deepEqual(saved.answers.items.map(a=>[a.choice,a.detail]),[['SQLite','단일 파일로 충분'],['','이번 주 금요일']]);
 assert.equal(saved.answers.extra,'외부 서비스는 쓰지 않기');assert.equal(saved.status,'paused');assert.equal(saved.questions_pending,true);
 await page.reload();await ready();await page.waitForSelector('#flow-questions-form');
 assert.ok(await page.locator('.flow-question').first().locator('input[value=SQLite]').isChecked());
 assert.equal(await page.locator('.flow-question').nth(1).locator('textarea').inputValue(),'이번 주 금요일');
 assert.equal(await page.locator('#flow-questions-form [type=submit]').textContent(),'답변을 전달하고 설계 시작');
 if(shots)await page.screenshot({path:path.join(out,'questions.png'),fullPage:true});
});
await step('잘못된 답변 요청은 저장되지 않음',async()=>{
 const bad=await json('execution/flow-action/'+flow,'POST',{action:'answers',answers:[{choice:'MySQL',detail:''},{choice:'',detail:''}],extra:'',proceed:false});
 assert.equal(bad.status,400);
 assert.equal((await json('execution/flows?task='+task.id)).body.flows[0].answers.items[0].choice,'SQLite');
});
await step('질문 HTML: 독립된 페이지로 열리고 답변을 모아 복사할 수 있음',async()=>{
 const [popup]=await Promise.all([context.waitForEvent('page'),page.click('#flow-questions-form a.button')]);watch(popup);await popup.waitForLoadState();
 const response=await popup.request.get(popup.url());assert.match(response.headers()['content-security-policy'],/^sandbox allow-scripts/);
 assert.match(await popup.locator('h1').textContent(),/결정이 필요한 질문 2개/);
 assert.equal(await popup.locator('article.question input[value=Postgres]').count(),1);
 assert.equal(await popup.locator('#d0').inputValue(),'단일 파일로 충분');
 await popup.locator('input[value=Postgres]').check();await popup.fill('#extra','추가');
 const text=await popup.inputValue('#output');
 assert.match(text,/# 결정 질문 답변\n작업: 저장 기능/);assert.match(text,/## 1\. 저장소는 무엇을 쓸까요\?\nPostgres\n상세: 단일 파일로 충분/);assert.match(text,/## 추가 지시\n추가/);
 assert.equal(await popup.evaluate(()=>fetch('/api/execution/access').then(r=>r.status).catch(()=>'blocked')),'blocked');   // sandboxed: no API access
 if(shots)await popup.screenshot({path:path.join(out,'questions-html.png'),fullPage:true});
 await popup.close();
});
await step('작업 보고서: MD·HTML·질문 양식 파일이 프로젝트의 task-reports/에 저장됨',async()=>{
 await page.click('#task-report-save');
 await page.waitForFunction(()=>document.querySelector('#task-report-info')?.textContent.includes('저장했습니다'));
 const paths=await page.locator('#task-report-info code').allTextContents();assert.equal(paths.length,3);
 for(const file of paths)assert.ok(fs.existsSync(file),file);
 assert.equal(path.basename(path.dirname(paths[0])),'task-reports');
 const md=fs.readFileSync(paths[0],'utf8');
 assert.match(md,/# 저장 기능 — 작업 보고서/);assert.match(md,/## 결정 질문과 답변/);assert.match(md,/- 답: SQLite \/ 단일 파일로 충분/);assert.match(md,/추가 지시: 외부 서비스는 쓰지 않기/);
 const html=fs.readFileSync(paths[1],'utf8');assert.ok(html.startsWith('<!doctype html>'));assert.ok(!/(src|href)="(?!#)[^"]*"/.test(html));
});
await step('작업 보고서 HTML: 새 창에서 표와 목차로 읽을 수 있고 MD 원문을 담고 있음',async()=>{
 const [popup]=await Promise.all([context.waitForEvent('page'),page.click('#task-report-view')]);watch(popup);await popup.waitForLoadState();
 assert.equal(await popup.locator('h1').count(),1);assert.match(await popup.locator('h1').textContent(),/저장 기능/);
 assert.match(await popup.locator('.eyebrow').first().textContent(),/작업 보고서 · 일시정지/);
 assert.ok(await popup.locator('.doc table').count()>=1);
 assert.ok((await popup.locator('nav .links a').allTextContents()).includes('결정 질문과 답변'));
 assert.match(await popup.evaluate(()=>JSON.parse(document.getElementById('data').textContent).markdown),/## 결정 질문과 답변/);
 const overflow=await popup.evaluate(()=>document.scrollingElement.scrollWidth-window.innerWidth);assert.ok(overflow<=1,'가로 넘침 '+overflow+'px');
 if(shots)await popup.screenshot({path:path.join(out,'task-report.png'),fullPage:true});
 await popup.setViewportSize({width:390,height:800});
 const narrow=await popup.evaluate(()=>document.scrollingElement.scrollWidth-window.innerWidth);assert.ok(narrow<=1,'390px 가로 넘침 '+narrow+'px');
 await popup.close();
});
await step('리서치: 완료되면 HTML 파일이 함께 생기고 새 창에서 볼 수 있음',async()=>{
 await page.goto(base+'/#project/'+board.id+'/pm');await page.reload();await ready();await page.waitForSelector('#pm-research-form');
 await page.fill('#pm-research-form [name=topic]','한국 간편결제 시장');await page.click('#pm-research-form [type=submit]');
 await page.waitForFunction(()=>[...document.querySelectorAll('.pm-research')].some(n=>n.textContent.includes('완료')));
 const stored=(await json('execution/research?board='+board.id)).body.research[0];
 assert.ok(stored.html_file.endsWith('.html'));assert.ok(fs.existsSync(stored.html_file));assert.equal(path.basename(path.dirname(stored.html_file)),'research-reports');
 const card=page.locator('.pm-research',{hasText:'한국 간편결제 시장'});
 const [popup]=await Promise.all([context.waitForEvent('page'),card.locator('a.button',{hasText:'HTML로 보기'}).click()]);watch(popup);await popup.waitForLoadState();
 assert.match(await popup.locator('.doc').textContent(),/시장 규모 100억/);
 assert.equal(await popup.locator('.sources a').count(),2);
 assert.match(await popup.locator('aside').textContent(),/한국 간편결제 시장/);
 if(shots)await popup.screenshot({path:path.join(out,'research-html.png'),fullPage:true});
 await popup.close();
});
await step('리서치 AI 구성: 실패하면 이유를 보여 주고 보고서는 그대로임',async()=>{
 const card=page.locator('.pm-research',{hasText:'한국 간편결제 시장'});
 await card.locator('[data-pm=research-compose]').click();      // the stand-in CLI answers with a report, not a digest
 await page.waitForFunction(()=>document.querySelector('.pm-html-actions [role=status]')?.textContent.includes('AI 구성'));
 const stored=(await json('execution/research?board='+board.id)).body.research[0];
 assert.equal(stored.digest_status,'failed');assert.equal(stored.status,'succeeded');assert.ok(stored.report.includes('시장 규모 100억'));
});
await step('보고서 폴더가 있어도 프로젝트의 변경 검사에 걸리지 않음',async()=>{
 const status=execFileSync('git',['-C',path.join(temp,'project'),'status','--porcelain','--','.',':(exclude)research-reports',':(exclude)task-reports'],{encoding:'utf8'});
 assert.equal(status,'');
 assert.match(execFileSync('git',['-C',path.join(temp,'project'),'status','--porcelain'],{encoding:'utf8'}),/task-reports\//);
});
await step('콘솔·페이지 오류 없음',async()=>{assert.equal(errors.join('\n'),'');});
}catch(e){results.push(['FAIL','실행 중단',e.message]);console.error(e);if(stderr)console.error(stderr.slice(-2000));}
finally{await browser?.close();await stop();fs.rmSync(temp,{recursive:true,force:true});
 const failed=results.filter(r=>r[0]!=='pass');fs.writeFileSync(path.join(out,'workspace-reports-smoke.json'),JSON.stringify({ran_at:new Date().toISOString(),cli:'no model is called',passed:results.length-failed.length,failed:failed.length,results},null,1));
 console.log('\n'+(results.length-failed.length)+' passed, '+failed.length+' failed');process.exit(failed.length?1:0);}
})();

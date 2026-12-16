// 나의 작업실 end-to-end check: real handler + workflow engine + run supervisor on a temporary
// database and project, driven through the real page. The `claude`/`codex` commands are the
// stand-in CLI from tests/test_workflows.py, so no model is called and no user project is touched.
// Usage: node scripts/workspace_app_smoke.cjs [--shots]
const {chromium}=require('../.local/browser-tools/node_modules/playwright');
const {spawn}=require('node:child_process');const {once}=require('node:events');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'workspace-app-'));
const out=path.join(root,'.local','workspace-ui-qa','final');fs.mkdirSync(out,{recursive:true});
const shots=process.argv.includes('--shots');
const results=[];let server,browser,base,seedTask,stderr='';
async function start(){let output='';server=spawn('python3',['-u',path.join(root,'scripts','workspace_qa_server.py'),temp],{cwd:root,stdio:['ignore','pipe','pipe']});server.stdout.on('data',b=>output+=b);server.stderr.on('data',b=>stderr+=b);for(let i=0;i<400&&!/READY/.test(output);i++){if(server.exitCode!==null)throw Error(stderr);await new Promise(r=>setTimeout(r,50));}const m=/READY (\d+) ([a-f0-9]+)/.exec(output);assert.ok(m,stderr);base='http://127.0.0.1:'+m[1];seedTask=m[2];}
async function stop(){if(server&&server.exitCode===null){const ended=once(server,'exit');server.kill('SIGTERM');await ended;}}
async function step(name,fn){try{await fn();results.push(['pass',name]);console.log('pass  '+name);}catch(e){results.push(['FAIL',name,e.message.replace(/\x1b\[[0-9;]*m/g,'').split('\n').slice(0,14).join('\n')]);console.log('FAIL  '+name+'\n      '+e.message.replace(/\x1b\[[0-9;]*m/g,'').split('\n').slice(0,14).join('\n      '));}}
(async()=>{try{
await start();browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
const context=await browser.newContext({viewport:{width:1440,height:900}}),page=await context.newPage(),errors=[];
page.setDefaultTimeout(20000);page.setDefaultNavigationTimeout(20000);
page.on('pageerror',e=>errors.push('pageerror: '+e.message));page.on('console',m=>{if(m.type()==='error'&&!/status of 40[0349]/.test(m.text()))errors.push('console: '+m.text());});
const json=async(p,method='GET',body)=>page.evaluate(async([p,method,body])=>{const r=await fetch('/api/'+p,{method,headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});return {status:r.status,body:await r.json()};},[p,method,body]);
const ready=()=>page.waitForFunction(()=>document.querySelector('#connection')?.textContent.includes('연결됨'));
const go=async hash=>{await page.goto(base+'/#'+hash);await ready();};
const stat=async id=>Number(await page.locator('[data-filter="'+id+'"] strong').textContent());
const titles=()=>page.locator('#tasks .task-card h3').allTextContents();
let board,noteBoard,created;

await step('서버 진입 경로와 자산 라우팅 (/, /kanban, workspace*.js/css)',async()=>{
 for(const asset of ['/','/kanban','/workspace.js','/workspace.css','/workspace-stage.js','/workspace-stage.css','/workspace-automation.js','/workspace-execution.js','/workspace-tools.js','/workspace-policies.js','/workspace-routing.js','/workspace-terminal.js','/workspace-graph.js','/workspace-discovery.js','/workspace-evaluations.js','/favicon.svg']){
  const r=await page.request.get(base+asset);assert.equal(r.status(),200,asset);assert.equal(await r.text(),fs.readFileSync(path.join(root,'web',asset==='/'?'workspace.html':asset==='/kanban'?'index.html':asset.slice(1)),'utf8'),asset+' differs from web/');}
 const html=fs.readFileSync(path.join(root,'web','workspace.html'),'utf8');for(const src of html.match(/(?:src|href)="\/[^"#]+"/g))assert.equal((await page.request.get(base+src.split('"')[1])).status(),200,src);
});
await step('실행 권한 없는 브라우저: 시작은 막히고 저장은 가능하다고 안내',async()=>{
 await go('home');await page.click('.home-create [data-action=new]');await page.waitForSelector('#task-form');
 await page.waitForFunction(()=>document.querySelector('#preflight')?.textContent.includes('./kanban open'));
 assert.ok(await page.locator('[data-submit=start]').isDisabled());assert.ok(await page.locator('[data-submit=save]').isEnabled());
 await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.querySelector('#modal').open);
});
const token=JSON.parse(fs.readFileSync(path.join(temp,'access.json'),'utf8')).token;
await page.goto(base+'/#access='+token);await ready();
await step('홈: 상태 카드 집계가 실제 API와 일치하고 필터로 동작',async()=>{
 const api=(await json('collaboration/tasks?archived=0')).body;board=(await json('collaboration/projects')).body.projects;
 noteBoard=board.find(p=>p.name==='노트 앱');board=board.find(p=>p.name==='QA 프로젝트');
 assert.equal(await stat('all'),api.counts.all);assert.equal(api.counts.all,2);assert.equal(await stat('running'),0);assert.equal(await stat('attention'),0);assert.equal(await stat('done'),0);
 assert.equal(await page.locator('.prompt-dock,#home-form,#home-goal').count(),0,'하단 입력칸이 남아 있음');
 await page.click('[data-filter=done]');await page.waitForFunction(()=>document.querySelector('#tasks').textContent.includes('조건에 맞는 작업이 없습니다'));
 assert.equal(await page.locator('[data-filter=done]').getAttribute('aria-pressed'),'true');assert.equal(await page.locator('#home-list-title').textContent(),'완료');
 await page.click('[data-filter=all]');await page.waitForFunction(()=>document.querySelectorAll('#tasks .task-card').length===2);
 assert.equal(await page.locator('#todo-count').textContent(),'0');assert.ok((await page.locator('#activity').textContent()).includes('작업을 만들었습니다'));
});
await step('프로젝트 선택: 검색, 프로젝트/작업본 구분, 선택 시 목록과 집계 변경',async()=>{
 await page.click('.picker[data-picker=home] .picker-button');
 let names=await page.locator('.picker-option b').allTextContents();assert.ok(names.some(n=>n.includes('QA 프로젝트'))&&!names.some(n=>n.includes('feature-a')),'작업본이 기본 목록에 섞임: '+names);
 assert.ok((await page.locator('.picker-count').textContent()).includes('프로젝트 2개'));
 await page.fill('.picker-pop input[type=search]','feature');assert.ok((await page.locator('.picker-list').textContent()).includes('조건에 맞는 프로젝트가 없습니다'));
 assert.equal(await page.locator('.picker-pop input[type=checkbox]').count(),0);assert.equal(await page.locator('.picker-option').count(),0,'검색으로 작업본이 노출됨');
 await page.fill('.picker-pop input[type=search]','QA');await page.keyboard.press('Enter');
 await page.waitForFunction(()=>document.querySelectorAll('#tasks .task-card').length===1);assert.deepEqual(await titles(),['정답 상수 수정']);assert.equal(await stat('all'),1);
 assert.ok((await page.locator('.picker[data-picker=home] .picker-label').textContent()).includes('QA 프로젝트'));
 await page.fill('#task-search','없는 작업');await page.waitForFunction(()=>document.querySelector('#tasks').textContent.includes('조건에 맞는 작업이 없습니다'));assert.equal(await stat('all'),0);
 await page.fill('#task-search','');await page.waitForFunction(()=>document.querySelectorAll('#tasks .task-card').length===1);
});
await step('홈 요청 경합: 늦게 도착한 이전 필터 응답이 현재 목록을 덮지 않음',async()=>{
 const pattern='**/api/collaboration/tasks?*';let release,arrived;
 const held=new Promise(r=>release=r),captured=new Promise(r=>arrived=r);
 const handler=async route=>{if(new URL(route.request().url()).searchParams.get('status')!=='done')return route.continue();const response=await route.fetch();arrived();await held;await route.fulfill({response});};
 await page.route(pattern,handler);
 try{await page.click('[data-filter=done]');await captured;await page.click('[data-filter=all]');await page.waitForFunction(()=>document.querySelector('[data-filter=all]').getAttribute('aria-pressed')==='true');release();await page.waitForTimeout(600);assert.deepEqual(await titles(),['정답 상수 수정']);assert.equal(await stat('all'),1);assert.equal(await page.locator('#home-list-title').textContent(),'전체 작업');}
 finally{release();await page.unroute(pattern,handler);}
});
await step('새 작업 모달: 넓은 2열, 고정 제목·하단, 선택한 프로젝트 전달, 시작 전 요약',async()=>{
 await page.click('.sidebar [data-action=new]');await page.waitForSelector('#task-form');await page.waitForFunction(()=>document.querySelector('#summary-checks')?.textContent.includes('시작·중단할 수 있습니다'));
 const box=await page.locator('#modal').boundingBox();assert.ok(box.width>=1100&&box.width<=1120,'모달 폭 '+box.width);
 assert.ok((await page.locator('.picker[data-picker=task] .picker-label').textContent()).includes('QA 프로젝트'));
 assert.ok((await page.locator('#summary-values').textContent()).includes('QA 프로젝트'));
 const main=await page.locator('.modal-main').boundingBox(),side=await page.locator('.modal-summary').boundingBox();assert.ok(side.x>main.x+main.width-1,'요약이 오른쪽 열이 아님');
 const top=()=>page.evaluate(()=>[document.querySelector('.modal-top').getBoundingClientRect().top,document.querySelector('.modal-actions').getBoundingClientRect().bottom]);
 const before=await top();await page.evaluate(()=>document.querySelector('.modal-body').scrollTo(0,9999));assert.deepEqual(await top(),before,'제목/하단 버튼이 스크롤에 따라 움직임');
 assert.ok(await page.evaluate(()=>document.querySelector('.modal-body').scrollTop>0));
 for(const text of ['무엇을 만들까요','어디에서 작업할까요','어떻게 진행할까요','단계별 담당','실행 준비'])assert.ok((await page.locator('.modal-main').textContent()).includes(text),text);
});
await step('새 작업 모달: 추가 담당 최대 4명·제거, 일정한 행 높이, 백엔드 계약과 같은 안내',async()=>{
 for(let i=0;i<3;i++)await page.click('[data-role-add=review]');
 assert.ok(await page.locator('[data-role-add=review]').isDisabled());assert.ok((await page.locator('[data-role-group=review] .role-group-actions').textContent()).includes('4/4명'));
 assert.equal(await page.locator('[data-role-add=plan],[data-role-add=code]').count(),0,'설계·구현에는 추가 담당이 없어야 함');
 await page.click('[data-role-add=test]');
 const heights=await page.$$eval('#task-form .role-row',rows=>rows.map(r=>Math.round(r.getBoundingClientRect().height)));assert.equal(new Set(heights).size,1,'행 높이가 다름: '+heights);
 const lefts=await page.$$eval('#task-form .role-row select[name$="-tool"]',n=>n.map(s=>Math.round(s.getBoundingClientRect().left)));assert.equal(new Set(lefts).size,1,'입력 열 정렬이 다름');
 await page.click('[data-role-group=review] [data-role-remove="2"]');assert.equal(await page.locator('[data-role-group=review] .role-row').count(),3);assert.ok(await page.locator('[data-role-add=review]').isEnabled());
 await page.click('[data-role-group=review] [data-role-remove="2"]');await page.click('[data-role-group=review] [data-role-remove="1"]');await page.click('[data-role-group=test] [data-role-remove="1"]');
 assert.equal(await page.locator('#task-form .role-row').count(),4);
});
await step('새 작업 모달: 모델명·노력 표시, 보통 미지원 모델은 상태를 밝힘',async()=>{
 assert.equal(await page.locator('[name=plan-effort]').inputValue(),'medium');
 await page.selectOption('[name=review-tool]','ollama');await page.waitForFunction(()=>document.querySelector('#preflight').textContent.includes('Ollama 모델을 선택하세요'));assert.ok(await page.locator('[data-submit=start]').isDisabled());
 await page.selectOption('[name=review-model]','qa-local:1b');assert.ok((await page.locator('[data-role-group=review]').textContent()).includes('보통 미지원'));assert.equal(await page.locator('[name=review-effort]').inputValue(),'on');
 assert.ok((await page.locator('#summary-values').textContent()).includes('qa-local:1b'));
 await page.click('[data-action=use-defaults]');await page.waitForFunction(()=>document.querySelector('[name=review-tool]').value==='claude');
 for(const r of ['plan','code','test','review']){await page.selectOption('[name='+r+'-tool]','codex');await page.selectOption('[name='+r+'-model]','qa');}
 assert.ok((await page.locator('#summary-values').textContent()).includes('QA Codex'));
});
await step('새 작업 모달: Enter·Shift+Enter·IME로 실행되지 않음, Escape·초점 복귀, 초안 유지',async()=>{
 await page.fill('[name=title]','입력 보존 확인');await page.press('[name=title]','Enter');
 assert.equal(await page.evaluate(()=>document.activeElement.name),'goal','작업 이름에서 Enter는 목표로 이동해야 함');assert.ok(await page.evaluate(()=>document.querySelector('#modal').open));
 await page.keyboard.type('첫 줄');await page.keyboard.press('Shift+Enter');await page.keyboard.type('둘째 줄');await page.keyboard.press('Enter');await page.keyboard.type('셋째 줄');
 assert.equal(await page.locator('[name=goal]').inputValue(),'첫 줄\n둘째 줄\n셋째 줄');
 await page.focus('[name=title]');await page.evaluate(()=>document.querySelector('[name=title]').dispatchEvent(new KeyboardEvent('keydown',{key:'Enter',isComposing:true,bubbles:true,cancelable:true})));
 assert.equal(await page.evaluate(()=>document.activeElement.name),'title','조합 중 Enter는 무시해야 함');
 assert.equal((await json('collaboration/tasks?archived=0')).body.total,2,'입력만으로 작업이 만들어짐');
 await page.click('[data-action="project-add"][aria-controls]');await page.fill('#project-name','중첩 등록');await page.fill('#project-path','/nonexistent/qa-folder');await page.click('[data-action=project-save]');
 await page.waitForFunction(()=>document.querySelector('#project-error').textContent.includes('존재하는 프로젝트 폴더'));
 await page.keyboard.press('Escape');assert.ok(await page.evaluate(()=>document.querySelector('#modal').open&&document.querySelector('#project-fields').hidden),'Escape는 등록 패널만 닫아야 함');
 await page.click('[data-action="project-add"][aria-controls]');await page.fill('#project-name','새로 등록한 프로젝트');await page.fill('#project-path',path.join(temp,'bin'));await page.click('[data-action=project-save]');
 await page.waitForFunction(()=>document.querySelector('.picker[data-picker=task] .picker-label').textContent.includes('새로 등록한 프로젝트'));
 assert.equal(await page.locator('[name=title]').inputValue(),'입력 보존 확인');assert.equal(await page.locator('[name=goal]').inputValue(),'첫 줄\n둘째 줄\n셋째 줄');
 await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.querySelector('#modal').open);
 assert.ok(await page.evaluate(()=>document.activeElement.matches('.sidebar [data-action=new]')),'닫은 뒤 초점이 연 버튼으로 돌아오지 않음');
 await page.click('.sidebar [data-action=new]');await page.waitForSelector('#task-form');
 assert.equal(await page.locator('[name=title]').inputValue(),'입력 보존 확인');assert.equal(await page.locator('[name=goal]').inputValue(),'첫 줄\n둘째 줄\n셋째 줄');assert.equal(await page.locator('[name=plan-tool]').inputValue(),'codex');
 await page.click('.picker[data-picker=task] .picker-button');await page.fill('.picker-pop input[type=search]','QA 프로젝트');await page.keyboard.press('Enter');
 await page.waitForFunction(()=>document.querySelector('#summary-values').textContent.includes('QA 프로젝트'));
});
await step('준비만 저장: 작업은 생기지만 아무것도 실행하지 않음',async()=>{
 await page.fill('[name=title]','저장만 한 작업');await page.click('[data-submit=save]');await page.waitForFunction(()=>!document.querySelector('#modal').open);
 await page.waitForFunction(()=>[...document.querySelectorAll('#tasks h3')].some(n=>n.textContent==='저장만 한 작업'));
 const tasks=(await json('collaboration/tasks?archived=0&board='+board.id)).body.tasks,saved=tasks.find(t=>t.title==='저장만 한 작업');assert.ok(saved);
 assert.equal((await json('execution/runs?task='+saved.id)).body.runs.length,0);assert.equal((await json('execution/flows?task='+saved.id)).body.flows.length,0);assert.equal(saved.phase,'ready');
 assert.equal(await stat('all'),2);assert.equal(await stat('running'),0);
 await page.click('.sidebar [data-action=new]');await page.waitForSelector('#task-form');assert.equal(await page.locator('[name=title]').inputValue(),'','저장 뒤에는 초안이 비워져야 함');
});
await step('작업 시작: 준비조건 통과 후 실제 자동 진행 시작, 계획 승인 전에는 구현하지 않음',async()=>{
 await page.fill('[name=title]','정답 고치기');await page.fill('[name=goal]','ANSWER를 42로 변경');
 for(const r of ['plan','code','test','review']){await page.selectOption('[name='+r+'-tool]','codex');await page.selectOption('[name='+r+'-model]','qa');}
 await page.waitForFunction(()=>!document.querySelector('[data-submit=start]').disabled);
 assert.ok((await page.locator('#preflight').textContent()).includes('사용 중인 도구 1개'));
 await page.click('[data-submit=start]');await page.waitForFunction(()=>/#task\/[0-9a-f]{32}$/.test(location.hash));created=await page.evaluate(()=>location.hash.slice(6));
 await page.waitForFunction(()=>document.querySelector('#task-status')?.textContent.includes('계획 확인 필요'),null,{timeout:60000});
 const flow=(await json('execution/flows?task='+created)).body.flows[0];assert.equal(flow.status,'awaiting_plan');assert.ok(flow.preparation,'AI 작업 준비 결과가 없음');assert.ok(!flow.attempts.some(a=>a.stage==='code'),'승인 전에 구현이 실행됨');
 assert.equal(fs.readFileSync(path.join(temp,'project','app.py'),'utf8'),'ANSWER=0\n','원본이 승인 전에 바뀜');
 assert.ok((await page.locator('#flow-callout').textContent()).includes('계획을 확인해 주세요'));assert.ok(await page.locator('#flow-plan-text').isVisible());
 assert.ok((await page.locator('#flow-preparation').textContent()).includes('AI 작업 준비'));
});
await step('홈·알림: 계획 확인 대기가 내 확인 필요로 집계되고 바로가기 제공',async()=>{
 await go('home');await page.waitForFunction(()=>document.querySelector('[data-filter=attention] strong').textContent==='1');
 assert.ok((await page.locator('#todo').textContent()).includes('정답 고치기'));assert.equal(await page.locator('#attention-count').textContent(),'1');assert.equal(await page.locator('#nav-attention').textContent(),'1');
 await page.click('[data-filter=attention]');await page.waitForFunction(()=>document.querySelectorAll('#tasks .task-card').length===1);assert.deepEqual(await titles(),['정답 고치기']);assert.ok((await page.locator('#tasks .open').textContent()).includes('계획 확인'));
 await page.click('#attention-button');await page.waitForSelector('.modal-list a');assert.ok((await page.locator('.modal-list').textContent()).includes('계획 확인 필요'));
 await page.click('.modal-list a');await page.waitForFunction(()=>location.hash.startsWith('#task/'));await ready();
});
await step('작업 탭: 진짜 탭 전환(내용·URL·뒤로가기·초점), 빈 탭 없음',async()=>{
 await go('task/'+created);const panes=['progress','chat','review','runs','graph','tools','terminal'];
 for(const tab of panes.slice(1)){await page.click('.tabs [data-tab='+tab+']');await page.waitForFunction(t=>location.hash.endsWith('/'+t)&&!document.querySelector('[data-pane='+t+']').hidden,tab);
  const visible=await page.$$eval('[data-pane]',n=>n.filter(p=>!p.hidden).map(p=>p.dataset.pane));assert.deepEqual(visible,[tab]);
  assert.ok((await page.locator('[data-pane='+tab+']').innerText()).trim().length>40,tab+' 탭이 비어 있음');assert.equal(await page.locator('.tabs [aria-current=page]').getAttribute('data-tab'),tab);
  assert.equal(await page.evaluate(()=>document.activeElement.dataset.pane),tab,'탭 전환 후 초점이 내용으로 가지 않음');}
 await page.goBack();await page.waitForFunction(()=>location.hash.endsWith('/tools')&&!document.querySelector('[data-pane=tools]').hidden);assert.deepEqual(await page.$$eval('[data-pane]',n=>n.filter(p=>!p.hidden).map(p=>p.dataset.pane)),['tools']);
 for(const tab of ['graph','runs','review','chat']){await page.goBack();await page.waitForFunction(t=>location.hash.endsWith('/'+t)&&!document.querySelector('[data-pane='+t+']').hidden,tab);}await page.goForward();await page.waitForFunction(()=>!document.querySelector('[data-pane=review]').hidden);await page.goBack();await page.waitForFunction(()=>!document.querySelector('[data-pane=chat]').hidden);assert.ok(await page.locator('#execution-panel').isVisible());assert.ok(!(await page.locator('#automation-panel').isVisible()));
 assert.ok((await page.locator('#runs-table').textContent()).includes('AI 응답 완료'));
});
await step('변경·검증: 검증 전에는 미검증으로 표시하고 반영을 막음',async()=>{
 await go('task/'+created+'/review');await page.waitForFunction(()=>document.querySelector('#review-state').textContent.includes('아직 검증을 마치지 않았습니다'));
 assert.ok((await page.locator('#flow-evidence').textContent()).includes('미검증'));assert.ok(await page.locator('#flow-apply').isDisabled());assert.ok((await page.locator('#apply-note').textContent()).includes('검증·검수를 마친 뒤'));
});
await step('계획 수정·승인 → 구현 → 검증 명령 → AI 테스트·검수 → 변경 확인 대기',async()=>{
 await go('task/'+created);await page.waitForSelector('#flow-plan-text:visible');
 await page.fill('#flow-plan-text',(await page.locator('#flow-plan-text').inputValue())+'\n- 기존 테스트 유지');await page.click('#flow-plan-save');await page.waitForFunction(()=>document.querySelector('#flow-plan-version').textContent.includes('버전 2'));
 assert.equal((await json('execution/flows?task='+created)).body.flows[0].status,'awaiting_plan','계획 저장만으로 구현이 시작됨');
 await page.click('#flow-plan-approve');await page.waitForFunction(()=>document.querySelector('#task-status')?.textContent.includes('변경 확인 필요'),null,{timeout:120000});
 const flow=(await json('execution/flows?task='+created)).body.flows[0];assert.equal(flow.status,'awaiting_approval');assert.ok(flow.approved_plan_revision>=2&&flow.approved_plan_revision===flow.plan_revision,'승인한 계획 버전이 최신 계획과 다름');assert.ok(flow.plan.includes('기존 테스트 유지'),'수정한 계획이 승인본에 없음');assert.ok(flow.verified_digest);
 for(const stage of ['plan','code','validate','test','review'])assert.ok(flow.attempts.some(a=>a.stage===stage),stage+' 단계 실행 기록 없음');
 assert.equal(fs.readFileSync(path.join(temp,'project','app.py'),'utf8'),'ANSWER=0\n','반영 확인 전에 원본이 바뀜');
 assert.ok(await page.locator('#flow-open-review').isVisible());await page.click('#flow-open-review');await page.waitForFunction(()=>location.hash.endsWith('/review'));
});
await step('수정 요청: 구현부터 재검증하고 이전 변경은 반영할 수 없음',async()=>{
 await page.click('#flow-diff');await page.waitForFunction(()=>!document.querySelector('#flow-apply').disabled);
 const before=(await json('execution/flows?task='+created)).body.flows[0];
 await page.click('#flow-revise-toggle');await page.fill('#flow-feedback','답을 유지하고 수정 요청 반영 주석을 추가해 주세요.');
 await page.click('#flow-revise');await page.waitForFunction(()=>document.querySelector('#flow-apply').disabled);
 await page.waitForFunction(()=>document.querySelector('#flow-review').hidden);assert.ok(await page.locator('#flow-apply').isDisabled());
 assert.equal(fs.readFileSync(path.join(temp,'project','app.py'),'utf8'),'ANSWER=0\n');
 await page.waitForFunction(()=>document.querySelector('#review-state').textContent.includes('변경을 확인해 주세요'),null,{timeout:120000});
 const after=(await json('execution/flows?task='+created)).body.flows[0];
 assert.equal(after.revisions.length,1);assert.equal(after.approved_plan_revision,before.approved_plan_revision);assert.notEqual(after.verified_digest,before.verified_digest);
 assert.deepEqual(after.attempts.slice(before.attempts.length).map(a=>a.stage),['code','validate','test','review']);
 assert.ok(await page.locator('#flow-apply').isDisabled(),'새 변경을 확인하기 전에 반영 버튼이 켜짐');assert.ok((await page.locator('#flow-revisions').textContent()).includes('수정 요청 1'));
});
await step('변경·검증: 파일 목록·diff·검증 근거·명시적 반영',async()=>{
 await page.waitForFunction(()=>document.querySelector('#review-state').textContent.includes('변경을 확인해 주세요'));
 assert.ok((await page.locator('#flow-evidence').textContent()).includes('통과'));assert.ok(await page.locator('#flow-apply').isDisabled(),'변경을 보기 전에는 반영할 수 없어야 함');
 await page.click('#flow-diff');await page.waitForSelector('#flow-files button');
 assert.ok((await page.locator('#flow-files').textContent()).includes('app.py'));assert.ok((await page.locator('#flow-patch .diff-line.add').first().textContent()).includes('ANSWER=42'));assert.ok((await page.locator('#flow-summary').textContent()).includes('파일 변경'));
 await page.waitForFunction(()=>!document.querySelector('#flow-apply').disabled);if(shots)await page.screenshot({path:path.join(out,'flow-review-1440.png'),fullPage:true});
 await page.click('#flow-apply');await page.waitForFunction(()=>document.querySelector('#task-status')?.textContent.includes('반영 완료'),null,{timeout:60000});
 assert.ok(fs.readFileSync(path.join(temp,'project','app.py'),'utf8').includes('# revised'));assert.ok((await page.locator('#review-state').textContent()).includes('원본에 반영했습니다'));
 await go('home');await page.waitForFunction(()=>document.querySelector('[data-filter=done] strong').textContent==='1');assert.equal(await stat('attention'),0);
 const item=(await json('collaboration/tasks?archived=0&status=done')).body.tasks;assert.deepEqual(item.map(t=>t.title),['정답 고치기']);
});
await step('실패·중단·재시작: 종료 후 새 진행을 시작할 수 있고 상태가 구분됨',async()=>{
 await go('task/'+seedTask);await page.waitForFunction(()=>!document.querySelector('#flow-start').disabled);await page.fill('#flow-validation','not json');await page.click('#flow-start');
 await page.waitForFunction(()=>document.querySelector('#flow-error').textContent.includes('문자열 배열'));assert.equal((await json('execution/flows?task='+seedTask)).body.flows.length,0);
 await page.selectOption('#flow-preset','python');await page.click('#flow-start');await page.waitForFunction(()=>!document.querySelector('#flow-cancel').hidden);
 await page.click('#flow-cancel');await page.waitForFunction(()=>document.querySelector('#flow-start')&&!document.querySelector('#flow-start').hidden,null,{timeout:60000});
 assert.equal((await json('execution/flows?task='+seedTask)).body.flows[0].status,'cancelled');assert.equal(await page.locator('#flow-start').textContent(),'새 자동 진행 시작');
 await page.click('.tabs [data-tab=runs]');assert.ok((await page.locator('#flow-history').textContent()).includes('종료됨'));
});
await step('직접 지휘: 대화에서 질문 실행, AI 응답 완료가 개발 완료로 집계되지 않음',async()=>{
 await go('task/'+seedTask+'/chat');await page.waitForFunction(()=>!document.querySelector('#run-question').disabled,null,{timeout:30000});
 await page.fill('#run-instruction','현재 구조를 설명해줘');await page.click('#run-question');
 await page.waitForFunction(()=>document.querySelector('#run-status').textContent.includes('AI 응답 완료'),null,{timeout:60000});
 assert.ok((await page.locator('#task-status').textContent()).includes('미반영'));
 const listed=(await json('collaboration/tasks?archived=0')).body.tasks.find(t=>t.id===seedTask);assert.equal(listed.phase,'ready');assert.equal(listed.run_status,'succeeded');
});
await step('프로젝트: 목록 검색·작업본 포함, 상세의 작업/작업 방식·규칙/검증 기준',async()=>{
 await go('projects');assert.equal(await page.locator('.project-card').count(),3);await page.check('#project-worktrees');assert.equal(await page.locator('.project-card').count(),6);
 await page.fill('#project-search','removed');assert.equal(await page.locator('.project-card').count(),1);assert.ok((await page.locator('.project-card').textContent()).includes('폴더를 찾을 수 없습니다'));
 await page.fill('#project-search','');await page.uncheck('#project-worktrees');
 await go('project/'+board.id);await page.waitForFunction(()=>document.querySelectorAll('#project-tasks .task-card').length===3);assert.ok((await page.locator('.right-rail').textContent()).includes('연결된 작업본'));
 await page.click('.tabs [data-tab=method]');await page.waitForSelector('#policy-import');await page.click('#policy-import');await page.waitForSelector('#policy-approval');
 assert.ok((await page.locator('#policy-approval textarea').inputValue()).includes('변경 전 테스트'));await page.check('#policy-approval [name=ack]');await page.click('#policy-approval button[type=submit]');
 await page.waitForFunction(()=>document.querySelector('#policy-current')?.textContent.includes('v1'));assert.ok(fs.readFileSync(path.join(temp,'project','AGENTS.md'),'utf8').includes('변경 전 테스트'),'원본 지침이 바뀜');
 await page.click('.tabs [data-tab=verify]');await page.waitForSelector('#verify-form');await page.selectOption('#verify-form [name=preset]','pytest');await page.click('#verify-form button[type=submit]');
 await page.waitForFunction(()=>document.querySelector('#verify-form')?.textContent.includes('저장된 프로젝트 기준'));assert.deepEqual((await json('collaboration/project-settings?board='+board.id)).body.validation,['pytest']);
 await page.click('.heading [data-action=project-task]');await page.waitForSelector('#task-form');await page.waitForFunction(()=>document.querySelector('#task-form [name=validation]').value==='["pytest"]');
 assert.ok((await page.locator('#preflight').textContent()).includes('공통 규칙 v1'));await page.keyboard.press('Escape');
 await page.click('.tabs [data-tab=verify]');await page.waitForSelector('#verify-form');await page.click('[data-action=verify-clear]');await page.waitForFunction(()=>document.querySelector('#verify-form')?.textContent.includes('저장된 기준이 없어'));
});
await step('프로젝트 작업 목록: 다음 페이지를 열면 누락 없이 이어 표시',async()=>{
 const response=(await json('collaboration/tasks?archived=0&board='+board.id)).body,pattern='**/api/collaboration/tasks?*';
 const handler=async route=>{const q=new URL(route.request().url()).searchParams;if(q.get('board')!==board.id)return route.continue();const offset=Number(q.get('offset')||0);await route.fulfill({json:{...response,tasks:response.tasks.slice(offset,offset+2),next_offset:offset+2<response.tasks.length?offset+2:null}});};
 await page.route(pattern,handler);
 try{await go('project/'+board.id);await page.waitForSelector('[data-action=project-tasks-more]');assert.equal(await page.locator('#project-tasks .task-card').count(),2);await page.click('[data-action=project-tasks-more]');await page.waitForFunction(()=>document.querySelectorAll('#project-tasks .task-card').length===3);assert.equal(await page.locator('[data-action=project-tasks-more]').count(),0);assert.equal(new Set(await page.locator('#project-tasks .task-card').evaluateAll(ns=>ns.map(n=>n.href))).size,3);}
 finally{await page.unroute(pattern,handler);}
});
await step('프로젝트 등록: 칸반 프로젝트로 연결, 잘못된 폴더는 거부',async()=>{
 await go('projects');await page.click('[data-action=project-register]');await page.fill('#project-form [name=name]','등록 확인');await page.fill('#project-form [name=directory]','relative/path');await page.click('#project-form button[type=submit]');
 await page.waitForFunction(()=>document.querySelector('#project-form .form-error').textContent.includes('절대 경로'));
 await page.fill('#project-form [name=directory]',path.join(temp,'state'));await page.click('#project-form button[type=submit]');await page.waitForFunction(()=>location.hash.startsWith('#project/'));
 const state=await json('state');assert.ok(state.body.boards.some(b=>b.name==='등록 확인'),'칸반 기록의 프로젝트 목록에 없음');
});
await step('도구함: 목록·상태·필요한 행동 우선, 기술 항목은 고급 설정, 4개 하위 탭',async()=>{
 await go('toolbox');await page.waitForSelector('.tool-card');assert.ok((await page.locator('.tool-card > .row .tag').textContent()).includes('선택 조합 미검증'),'기본 모델과 qa 모델 검증을 같다고 취급함');
 const defaults=(await json('collaboration/defaults')).body;defaults.roles.code.model='qa';assert.equal((await json('collaboration/defaults','POST',{roles:defaults.roles,revision:defaults.revision})).status,200);await page.reload();await ready();await page.waitForSelector('.tool-card');const card=await page.locator('.tool-card').first().innerText();
 for(const text of ['answer-review','사용 준비됨','설치 파일 · 확인됨','연결 · 확인됨','대표 과제 · 확인됨','필요한 행동'])assert.ok(card.includes(text),text);
 assert.ok(!(await page.locator('#tool-register').isVisible())&&!(await page.locator('#tool-combination').isVisible()),'기술 입력이 기본 화면에 노출됨');
 await page.click('.tool-card [data-tool-action=install]');await page.waitForFunction(()=>document.querySelector('.tool-card').textContent.includes('꺼져 있음'));
 assert.equal((await json('execution/tools')).body.tools[0].enabled,false);await page.click('.tool-card [data-tool-action=install]');await page.waitForFunction(()=>document.querySelector('.tool-card').textContent.includes('사용 준비됨'));
 assert.equal(await page.locator('#tool-role').inputValue(),'code','Codex 전용 도구는 Codex 담당이 먼저 선택되어야 함');
 await page.selectOption('#tool-role','plan');assert.ok((await page.locator('.tool-card').textContent()).includes('담당 변경 필요'));assert.ok(!(await page.locator('.tool-card > .row .tag').textContent()).includes('사용 준비됨'));
 await page.click('.tool-card [data-tool-action=select-role]');assert.equal(await page.locator('#tool-role').inputValue(),'code');
 await page.selectOption('#tool-role','code');await page.click('.tool-card [data-tool-action=connection]');await page.waitForFunction(()=>document.querySelector('.tool-checks').textContent.includes('연결 · 확인됨'));
 for(const [tab,text] of [['recommended','정기 탐색'],['trials','비교 시험'],['updates','활성 버전과 복구']]){await page.click('.tabs [data-tab='+tab+']');await page.waitForFunction(t=>document.querySelector('#main .card')?.innerText.includes(t),text);}
 assert.ok(!(await page.locator('#trial-form').isVisible()),'업데이트 탭에 비교 시험 폼이 보임');
 for(const [old,now] of [['tools','toolbox/active'],['discovery','toolbox/recommended'],['evaluations','toolbox/trials'],['policies','projects'],['settings','settings']]){await page.goto(base+'/#'+old);await page.waitForFunction(h=>location.hash==='#'+h,now);await ready();}
});
await step('도구함: 서로 다른 조합의 통과 기록을 사용 준비로 오인하지 않음',async()=>{
 const pattern='**/api/execution/tool-overview',handler=async route=>{const response=await route.fetch(),body=await response.json();for(const t of body.tools)t.ready_combinations=[];await route.fulfill({response,json:body});};
 await page.route(pattern,handler);
 try{await go('toolbox');await page.waitForSelector('.tool-card');await page.selectOption('#tool-role','code');assert.ok((await page.locator('.tool-card > .row .tag').textContent()).includes('선택 조합 미검증'));assert.ok(!(await page.locator('.tool-card').textContent()).includes('사용 준비됨'));}
 finally{await page.unroute(pattern,handler);}
});
await step('터미널: 독립 화면, 기록 조회와 입력 권한 구분',async()=>{
 await go('terminal');assert.ok((await page.locator('.terminal-list').textContent()).includes('정답 고치기'));await page.click('.terminal-list a >> text=정답 고치기');await page.waitForSelector('#terminal-open');
 assert.ok((await page.locator('#terminal-mode').textContent()).includes('터미널 닫힘'));await page.click('#terminal-open');await page.waitForFunction(()=>document.querySelector('#terminal-mode').textContent.includes('입력 권한: 이 탭'),null,{timeout:20000});
 await page.fill('#terminal-input textarea','echo qa-terminal-ok');await page.click('#terminal-input button[type=submit]');await page.waitForFunction(()=>document.querySelector('#terminal-output').textContent.split('qa-terminal-ok').length>2,null,{timeout:20000});
 await page.click('#terminal-release');await page.waitForFunction(()=>document.querySelector('#terminal-mode').textContent.includes('기록 조회 전용'));assert.ok(await page.locator('#terminal-input textarea').isDisabled());
 await page.click('#terminal-claim');await page.waitForFunction(()=>document.querySelector('#terminal-mode').textContent.includes('입력 권한: 이 탭'));await page.click('#terminal-close');await page.waitForFunction(()=>document.querySelector('#terminal-mode').textContent.includes('터미널 닫힘'),null,{timeout:20000});
});
await step('보관함: 보관·검색·복원이 실제 API에 반영',async()=>{
 await go('archive');assert.ok((await page.locator('#archive-list').textContent()).includes('예전 정리 작업'));await page.fill('#archive-search','없음');assert.ok((await page.locator('#archive-list').textContent()).includes('검색된 작업이 없습니다'));await page.fill('#archive-search','');
 await page.click('[data-action=restore]');await page.waitForFunction(()=>document.querySelector('#archive-list').textContent.includes('보관한 작업이 없습니다'));
 assert.ok((await json('collaboration/tasks?archived=0')).body.tasks.some(t=>t.title==='예전 정리 작업'));
 const restored=(await json('collaboration/tasks?archived=0')).body.tasks.find(t=>t.title==='예전 정리 작업');await go('task/'+restored.id);await page.click('[data-action=archive-task]');await page.waitForFunction(()=>location.hash==='#archive');await ready();
 assert.ok((await page.locator('#archive-list').textContent()).includes('예전 정리 작업'));
});
await step('설정: 기본 팀 저장, 컴퓨터·연동·저장 공간은 실제 상태와 미지원 범위를 밝힘',async()=>{
 await go('settings');await page.selectOption('#defaults-form [name=plan-tool]','codex');await page.selectOption('#defaults-form [name=plan-model]','qa');await page.click('#defaults-form button[type=submit]');
 await page.waitForFunction(()=>!document.querySelector('#toast').hidden);assert.equal((await json('collaboration/defaults')).body.roles.plan.tool,'codex');
 await page.click('.tabs [data-tab=computers]');await page.waitForSelector('#execution-capacity');await page.selectOption('#execution-capacity','2');await page.click('#execution-capacity-save');
 await page.waitForFunction(async()=>(await (await fetch('/api/execution/configuration')).json()).parallelism===2);
 await page.click('.tabs [data-tab=integrations]');await page.waitForFunction(()=>document.querySelector('#integration-records')?.textContent.includes('Obsidian 저장'));
 const text=await page.locator('#main').innerText();assert.ok(text.includes('QA Codex'));assert.ok(text.includes('수집기 없이 실행 중')&&text.includes('Obsidian 연동을 사용할 수 없습니다'),'격리 서버에는 수집기·Obsidian이 없으므로 사용 불가로 표시해야 함');
 await page.click('.tabs [data-tab=storage]');await page.waitForFunction(()=>document.querySelector('#storage-panel')?.textContent.includes('작업실 사용 공간'));
 const storage=(await json('collaboration/storage')).body;assert.ok(storage.workspaces.length>=1);assert.equal(await page.locator('#storage-panel tbody tr').count(),storage.workspaces.length);
 assert.ok((await page.locator('#storage-panel').textContent()).includes('정리(삭제)는 아직 지원하지 않습니다'));assert.equal(await page.locator('#storage-panel button').count(),0,'지원하지 않는 정리 버튼이 있음');
});
await step('검색(⌘K): 작업과 프로젝트를 실제 데이터에서 찾음',async()=>{
 await go('home');const previousFocus=await page.evaluate(()=>document.activeElement.id);await page.keyboard.press('Meta+k');await page.waitForSelector('#global-search');await page.fill('#global-search','정답');await page.waitForFunction(()=>document.querySelectorAll('#global-results a').length>=2);
 await page.fill('#global-search','feature-a');await page.waitForFunction(()=>document.querySelector('#global-results').textContent.includes('작업본'));
 await page.fill('#global-search','zzzz없음');await page.waitForFunction(()=>document.querySelector('#global-results').textContent.includes('검색 결과가 없습니다'));await page.keyboard.press('Escape');await page.waitForFunction(()=>!document.querySelector('#modal').open);await page.waitForFunction(id=>document.activeElement.id===id,previousFocus);
});
await step('이전 버전 서버와의 조합: 미지원 API를 0건으로 숨기지 않고 서버 업데이트 필요로 표시',async()=>{
 const old=await context.newPage();const strip=async(route,keys)=>{const response=await route.fetch(),body=await response.json();for(const key of keys)delete body[key];if(body.tasks)body.tasks.forEach(t=>{delete t.phase;delete t.flow_stage;delete t.summary;});if(body.projects)body.projects.forEach(p=>{for(const k of ['kind','exists','root_directory','parent_id','group'])delete p[k];});await route.fulfill({response,json:body});};
 await old.route('**/api/collaboration/projects',r=>strip(r,['api']));await old.route('**/api/collaboration/tasks?*',r=>strip(r,['api','counts']));
 for(const p of ['collaboration/overview*','collaboration/storage','collaboration/integrations','collaboration/project-settings*','execution/tool-overview'])await old.route('**/api/'+p,r=>r.fulfill({status:404,json:{error:'Not found'}}));
 await old.goto(base+'/#home');await old.waitForFunction(()=>document.querySelector('#connection')?.textContent.includes('연결됨'));
 assert.ok((await old.locator('#server-notice').textContent()).includes('서버 업데이트 필요'));assert.equal(await old.locator('[data-filter=all] strong').textContent(),'–');assert.ok((await old.locator('#todo').textContent()).includes('서버 업데이트 필요'));assert.ok((await old.locator('#activity').textContent()).includes('서버 업데이트 필요'));
 assert.ok(await old.locator('#tasks .task-card').count()>=3,'기존 목록 기능은 그대로 보여야 함');await old.click('[data-filter=done]');assert.deepEqual(await old.locator('#tasks .task-card h3').allTextContents(),['정답 고치기']);
 await old.goto(base+'/#settings/storage');await old.waitForFunction(()=>document.querySelector('#storage-panel')?.textContent.includes('서버 업데이트 필요'));
 await old.goto(base+'/#toolbox');await old.waitForFunction(()=>document.querySelector('#tool-list')?.textContent.includes('서버 업데이트 필요'));assert.ok((await old.locator('#tool-list').textContent()).includes('answer-review'));await old.close();
});
const sizes=[[1366,768],[1440,900],[1920,1080],[2560,1440]],type={};
const routes=()=>['home','projects','project/'+board.id,'project/'+board.id+'/method','project/'+board.id+'/verify','task/'+created,'task/'+created+'/chat','task/'+created+'/review','task/'+created+'/runs','task/'+created+'/graph','task/'+created+'/tools','task/'+created+'/terminal','toolbox/active','toolbox/recommended','toolbox/trials','toolbox/updates','terminal','terminal/'+created,'archive','settings/team','settings/computers','settings/integrations','settings/storage'];
for(const [w,h] of sizes)await step('화면 '+w+'x'+h+': 전체 route 순회 — 가로 넘침·오류·빈 화면 없음, 글자 크기 고정',async()=>{
 await page.setViewportSize({width:w,height:h});const dir=path.join(out,w+'x'+h);if(shots)fs.mkdirSync(dir,{recursive:true});
 for(const r of routes()){await go(r);if(r==='home'){await page.click('[data-filter=all]');await page.waitForFunction(()=>document.querySelector('[data-filter=all]').getAttribute('aria-pressed')==='true');}await page.waitForTimeout(350);
  const info=await page.evaluate(()=>({overflow:document.documentElement.scrollWidth-innerWidth,error:document.querySelector('#error').hidden?'':document.querySelector('#error').textContent,text:document.querySelector('#main').innerText.trim().length,body:getComputedStyle(document.body).fontSize,h1:getComputedStyle(document.querySelector('h1')).fontSize,main:Math.round(document.querySelector('#main').getBoundingClientRect().width),loading:!!document.querySelector('#main .loading')}));
  assert.equal(await page.locator('#modal').evaluate(n=>n.open),false,r+' 화면 위에 모달이 남아 있음');assert.equal(info.overflow,0,r+' 가로 넘침 '+info.overflow);assert.equal(info.error,'',r+' 오류 표시: '+info.error);assert.ok(info.text>60,r+' 내용이 비어 있음');assert.ok(!info.loading,r+' 불러오는 중 상태로 멈춤');assert.ok(info.main<=1560,r+' 본문 폭 상한 초과 '+info.main);
  type[r]=type[r]||[info.body,info.h1];assert.deepEqual([info.body,info.h1],type[r],r+' 글자 크기가 화면 폭에 따라 달라짐');
  if(shots)await page.screenshot({path:path.join(dir,r.replace(created,'task').replace(board.id,'project').replaceAll('/','_')+'.png'),fullPage:false});}
 await go('home');await page.click('.sidebar [data-action=new]');await page.waitForSelector('#task-form');await page.waitForTimeout(300);
 const modal=await page.evaluate(()=>{const d=document.querySelector('#modal').getBoundingClientRect();return {w:Math.round(d.width),fits:d.bottom<=innerHeight&&d.top>=0,font:getComputedStyle(document.querySelector('#modal h2')).fontSize};});assert.ok(modal.fits&&modal.w<=1120,'모달이 화면을 벗어남 '+JSON.stringify(modal));assert.equal(modal.font,'18px');
 if(shots)await page.screenshot({path:path.join(dir,'new-task-modal.png')});await page.keyboard.press('Escape');
});
await page.setViewportSize({width:1440,height:900});
await step('동작하지 않는 버튼 없음: 화면의 모든 버튼이 핸들러 또는 폼 제출에 연결',async()=>{
 const dead=[];for(const r of routes()){await go(r);await page.waitForTimeout(250);
  dead.push(...await page.evaluate(route=>[...document.querySelectorAll('#main button, .sidebar button, .topbar button')].filter(b=>!b.dataset.action&&!b.onclick&&b.type!=='submit'&&!Object.keys(b.dataset).length&&!b.id).map(b=>route+': '+b.textContent.trim()),r));}
 assert.deepEqual(dead,[]);
});
await step('칸반 기록: 기존 화면 유지, 작업실로 돌아오는 링크',async()=>{
 await page.goto(base+'/kanban');await page.waitForSelector('.brand');assert.ok((await page.locator('.workspace-nav').innerText()).includes('나의 작업실'));
 assert.equal(await page.evaluate(()=>getComputedStyle(document.body).colorScheme),'dark');
});
await step('이미지 붙여넣기: 대화·작업 목표에 넣고 다시 보기, 보낼 때만 저장, 명령 입력칸은 거부',async()=>{
 const folder=path.join(temp,'state','attachments'),saved=()=>fs.existsSync(folder)?fs.readdirSync(folder).length:0,before=saved();
 const paste=(selector,colors,text='',type='image/png')=>page.evaluate(async([selector,colors,text,type])=>{const area=document.querySelector(selector);area.focus();const data=new DataTransfer();for(const color of colors){const c=document.createElement('canvas');c.width=400;c.height=200;const g=c.getContext('2d');g.fillStyle=color;g.fillRect(0,0,400,200);const blob=await new Promise(r=>c.toBlob(r,'image/png'));data.items.add(new File([blob],'image.png',{type}));}if(text)data.setData('text/plain',text);area.dispatchEvent(new ClipboardEvent('paste',{clipboardData:data,bubbles:true,cancelable:true}));},[selector,colors,text,type]);
 const shown=n=>page.waitForFunction(n=>document.querySelectorAll('.text-images .text-image').length===n,n);
 await go('task/'+seedTask+'/chat');await page.waitForFunction(()=>!document.querySelector('#run-question').disabled,null,{timeout:30000});const field='#run-instruction';
 await paste(field,['red'],'표에서 복사한 글');await page.waitForTimeout(300);await shown(0);
 await paste(field,['red'],'','image/tiff');await page.waitForFunction(()=>document.querySelector('.text-images')?.textContent.includes('PNG'));
 await page.fill(field,'이 화면을 설명해줘');await paste(field,['red','blue']);await shown(2);
 assert.match(await page.inputValue(field),/^이 화면을 설명해줘 \[이미지 [0-9a-f]{16}\] \[이미지 [0-9a-f]{16}\] $/);
 assert.deepEqual(await page.evaluate(()=>[...document.querySelectorAll('.text-images canvas')].map(c=>[...c.getContext('2d').getImageData(5,5,1,1).data.slice(0,3)])),[[255,0,0],[0,0,255]]);
 await page.locator('.text-images [aria-label$=" 빼기"]').first().click();await shown(1);assert.equal((await page.inputValue(field)).match(/이미지 [0-9a-f]/g).length,1);
 if(process.argv.includes('--shots')){fs.mkdirSync(path.join(root,'.local','workspace-ui-qa'),{recursive:true});await page.locator('.composer').screenshot({path:path.join(root,'.local','workspace-ui-qa','paste-composer.png')});}
 assert.equal(saved(),before,'보내기 전에 저장됨');
 // A picture opens over the page, at its full size, also before it is sent; the text below stays.
 const viewer=page.locator('.image-viewer'),closed=()=>page.waitForFunction(()=>!document.querySelector('.image-viewer').open),tabs=context.pages().length,draft=await page.inputValue(field);
 const width=()=>page.evaluate(()=>{const n=document.querySelector('.image-viewer-body').firstElementChild;return n?.naturalWidth??n?.width;});
 await page.locator('.text-image-view').first().click();await viewer.waitFor();assert.equal(await width(),400);
 if(process.argv.includes('--shots'))await page.screenshot({path:path.join(root,'.local','workspace-ui-qa','image-viewer.png')});
 await page.click('.image-viewer [data-view=size]');assert.equal(await page.locator('.image-viewer.actual').count(),1);
 await page.click('.image-viewer [data-view=close]');await closed();assert.equal(await page.inputValue(field),draft);
 await page.click('#run-question');await page.waitForFunction(()=>document.querySelector('#run-request img')?.naturalWidth===400&&document.querySelector('#run-status').textContent.includes('AI 응답 완료'),null,{timeout:60000});
 await shown(0);assert.equal(saved(),before+1,'뺀 이미지가 저장됨');
 await page.reload();await page.waitForFunction(()=>document.querySelector('#run-request img')?.naturalWidth===400);
 const address=page.url();await page.click('#run-request a[data-image]');await page.waitForFunction(()=>document.querySelector('.image-viewer[open] img')?.naturalWidth===400);
 await page.keyboard.press('Escape');await closed();
 await page.click('#run-request a[data-image]');await viewer.waitFor();await page.mouse.click(20,400);await closed();
 assert.equal(page.url(),address);assert.equal(context.pages().length,tabs,'새 탭이 열림');
 if(process.argv.includes('--shots'))await page.locator('.run-history').screenshot({path:path.join(root,'.local','workspace-ui-qa','paste-sent.png')});
 // A goal: kept in the draft, stored with the task, shown as a picture, editable with the picture still there.
 await page.evaluate(()=>document.querySelector('#run-instruction').value='');await go('home');await page.locator('[data-action=new]').first().click();await page.waitForSelector('#task-form');
 await page.fill('#task-form [name=goal]','화면을 고친다');await paste('#task-form [name=goal]',['lime']);await shown(1);const goal=await page.inputValue('#task-form [name=goal]');
 if(process.argv.includes('--shots'))await page.screenshot({path:path.join(root,'.local','workspace-ui-qa','paste-goal.png')});
 assert.equal(saved(),before+1);await page.keyboard.press('Escape');
 const made=await page.evaluate(async([goal,seed])=>{const t=await api('collaboration/tasks/'+seed),id=crypto.randomUUID().replaceAll('-','');return api('collaboration/tasks','POST',{id,board_id:t.board_id,title:'그림 작업',goal,roles:t.roles});},[goal,seedTask]);
 assert.equal(saved(),before+2);await go('task/'+made.id);await page.waitForFunction(()=>[...document.querySelectorAll('#main .text-image img')].some(i=>i.naturalWidth===400));assert.ok(!(await page.locator('#main [data-pane=progress]').innerText()).includes('[이미지'));
 await page.click('[data-action=edit]');await page.waitForSelector('#task-form');await page.waitForFunction(()=>document.querySelector('#task-form .text-images img')?.naturalWidth===400);
 // Over the edit form: Escape closes the picture only.
 await page.click('#task-form .text-image-view');await viewer.waitFor();await page.keyboard.press('Escape');await closed();assert.ok(await page.locator('#task-form').isVisible());await page.keyboard.press('Escape');
 const failed=await page.evaluate(async id=>{try{const t=await api('collaboration/tasks/'+id);await api('collaboration/tasks/'+id,'PATCH',{revision:t.revision,title:t.title,goal:'[이미지 0000000000000000]',roles:t.roles});return '';}catch(e){return e.message;}},made.id);assert.ok(failed.includes('다시 붙여넣어'));
 // Commands are not read by an AI.
 await page.evaluate(()=>{const area=document.createElement('textarea');area.name='command';area.id='qa-command';document.querySelector('#main').append(area);});await paste('#qa-command',['red']);
 await page.waitForFunction(()=>document.querySelector('#qa-command+.text-images')?.textContent.includes('글만'));assert.equal(await page.inputValue('#qa-command'),'');
 await page.evaluate(async id=>{const t=await api('collaboration/tasks/'+id);await api('collaboration/tasks/'+id,'PATCH',{revision:t.revision,archived:true});},made.id);
});
await step('콘솔·페이지 오류 없음',async()=>{assert.equal(errors.join('\n'),'');});
}catch(e){results.push(['FAIL','실행 중단',e.message]);console.error(e);if(stderr)console.error(stderr.slice(-2000));}
finally{await browser?.close();await stop();fs.rmSync(temp,{recursive:true,force:true});
 const failed=results.filter(r=>r[0]!=='pass');fs.writeFileSync(path.join(out,'workspace-app-smoke.json'),JSON.stringify({ran_at:new Date().toISOString(),cli:'stand-in (tests/test_workflows.py FLOW_FAKE) — no real model',passed:results.length-failed.length,failed:failed.length,results},null,1));
 console.log('\n'+(results.length-failed.length)+' passed, '+failed.length+' failed');process.exit(failed.length?1:0);}
})();

// Leaving a stuck state on the real page: return to the approved change, settle an interrupted apply, discard a
// rule draft. Real handler and workflow engine on temporary data with a stand-in CLI. No model is called.
// Usage: node scripts/workspace_exits_smoke.cjs [--shots]
const {chromium}=require('../.local/browser-tools/node_modules/playwright');
const {spawn,execFileSync}=require('node:child_process');const {once}=require('node:events');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),temp=fs.mkdtempSync(path.join(os.tmpdir(),'workspace-exits-'));
const out=path.join(root,'.local','workspace-ui-qa','exits');fs.mkdirSync(out,{recursive:true});
const shots=process.argv.includes('--shots');
const results=[];let server,browser,base,stderr='';
async function start(){let output='';server=spawn('python3',['-u',path.join(root,'scripts','workspace_qa_server.py'),temp],{cwd:root,stdio:['ignore','pipe','pipe']});server.stdout.on('data',b=>output+=b);server.stderr.on('data',b=>stderr+=b);for(let i=0;i<400&&!/READY/.test(output);i++){if(server.exitCode!==null)throw new Error('QA server exited: '+stderr);await new Promise(r=>setTimeout(r,50));}const port=/READY (\d+)/.exec(output);if(!port)throw new Error('QA server did not start: '+stderr);base='http://127.0.0.1:'+port[1];}
async function stop(){if(server&&server.exitCode===null){const ended=once(server,'exit');server.kill('SIGTERM');await ended;}}
async function step(name,fn){try{await fn();results.push(['pass',name]);console.log('pass  '+name);}catch(e){const text=e.message.replace(/\x1b\[[0-9;]*m/g,'').split('\n').slice(0,14);results.push(['FAIL',name,text.join('\n')]);console.log('FAIL  '+name+'\n      '+text.join('\n      '));}}
const id=()=>[...Array(32)].map(()=>Math.floor(Math.random()*16).toString(16)).join('');

(async()=>{try{
await start();
browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
const context=await browser.newContext({viewport:{width:1440,height:900}}),page=await context.newPage(),errors=[];
page.setDefaultTimeout(15000);page.setDefaultNavigationTimeout(15000);
page.on('pageerror',e=>errors.push('pageerror: '+e.message));page.on('console',m=>{if(m.type()==='error'&&!/status of 40[0349]|api\/execution\/access/.test(m.text()))errors.push('console: '+m.text());});
const json=async(p,method='GET',body)=>page.evaluate(async([p,method,body])=>{const r=await fetch('/api/'+p,{method,headers:{'Content-Type':'application/json'},body:body?JSON.stringify(body):undefined});return {status:r.status,body:await r.json()};},[p,method,body]);
const ready=()=>page.waitForFunction(()=>document.querySelector('#connection')?.textContent.includes('연결됨'));
const token=JSON.parse(fs.readFileSync(path.join(temp,'access.json'),'utf8')).token;let task,board;const flow=id();
const current=async()=>(await json('execution/flows?task='+task.id)).body.flows.find(f=>f.id===flow);
const reach=async status=>{for(let i=0;i<300;i++){const state=await current();if(state.status===status)return state;if(!['running','waiting_capacity'].includes(state.status))throw new Error('unexpected '+state.status+' '+state.error);await new Promise(r=>setTimeout(r,100));}throw new Error('timeout waiting for '+status);};
const exit=async label=>{const [response]=await Promise.all([page.waitForResponse(r=>r.url().includes('/execution/flow-action/')),page.locator('#flow-callout button',{hasText:label}).click()]);return response.status();};
const open=async tab=>{await page.goto(base+'/#task/'+task.id+(tab?'/'+tab:''));await page.reload();await ready();};
// What a server stopped in the middle of `git apply` leaves behind.
const database=execFileSync('find',[temp,'-name','*.sqlite3'],{encoding:'utf8'}).trim().split('\n')[0];
const interrupt=patch=>execFileSync('python3',['-c',"import json,sqlite3,sys\ndb=sqlite3.connect(sys.argv[1],timeout=20)\nd=json.loads(db.execute('SELECT document FROM workspace_flows WHERE id=?',(sys.argv[2],)).fetchone()[0])\nd.update(status='needs_review',patch_file=sys.argv[3],error='반영 완료 여부를 확인하지 못했습니다.')\ndb.execute('UPDATE workspace_flows SET status=?,document=? WHERE id=?',('needs_review',json.dumps(d,ensure_ascii=False),sys.argv[2]))\ndb.commit()",database,flow,patch]);
await page.goto(base+'/#access='+token);await ready();
await step('야간 진행 → 프로젝트 기억과 완료 조건 → 직접 반영 → 되돌리기',async()=>{
 const board=(await json('collaboration/projects')).body.projects.find(p=>p.name==='QA 프로젝트');
 const first=(await json('collaboration/tasks')).body.tasks[0],roles=(await json('collaboration/tasks/'+first.id)).body.roles;
 task=(await json('collaboration/tasks','POST',{id:id(),board_id:board.id,title:'야간 실행',goal:'ANSWER를 42로 바꾼다',roles})).body;
 await open();
 await page.click('#run-memory summary');
 await page.fill('#run-memory textarea','표준 라이브러리만 사용');
 await page.click('#run-memory [data-save]');
 await page.waitForFunction(()=>document.querySelector('#run-memory [role=status]').textContent.includes('저장했습니다'));
 await page.click('#flow-setup .run-options summary');
 await page.selectOption('#run-mode','night');
 await page.fill('#run-criteria','ANSWER는 42');
 await page.check('#run-use-memory');
 await page.selectOption('#flow-preset','custom');
 await page.fill('#flow-validation','["python3","-m","unittest","test_app"]');
 await page.click('#flow-start');
 await page.waitForFunction(()=>document.querySelector('#flow-setup').hidden);
 await page.waitForFunction(()=>document.querySelector('#task-status').textContent.includes('변경 확인'),null,{timeout:50000});
 const item=(await json('execution/flows?task='+task.id)).body.flows[0];
 assert.equal(item.automation.memory,'표준 라이브러리만 사용');
 assert.equal(item.automation.mode,'night');
 await open('review');
 await page.click('#flow-diff');
 await page.waitForSelector('#run-confirm select');
 assert.ok(await page.locator('#flow-apply').isDisabled());
 await page.selectOption('#run-confirm select','verified');
 const [saved]=await Promise.all([page.waitForResponse(r=>r.url().includes('/execution/flow-action/')),page.click('#run-confirm [data-save]')]);
 assert.equal(saved.status(),200,JSON.stringify((await saved.json()).error));
 await page.click('#flow-apply');
 await page.waitForSelector('#run-confirm [data-undo]');
 page.once('dialog',dialog=>dialog.accept());
 await page.click('#run-confirm [data-undo]');
 await page.waitForFunction(()=>document.querySelector('#review-state').textContent.includes('되돌렸습니다'));
 assert.ok((await json('execution/flows?task='+task.id)).body.flows[0].undone_at);
 await json('execution/project-memory/'+task.id,'POST',{text:''});
});
await step('이전 코드의 추가 검증 기록과 화면 문구를 안전하게 표시',async()=>{
 const pattern='**/api/execution/flows?task='+task.id;
 await page.route(pattern,async route=>{
  const response=await route.fetch(),data=await response.json();
  data.flows[0].followup={digest:'older',observations:[{path:'/demo',title:'팝업',steps:[
   {action:'Esc',result:'닫힘 <em>화면 문구</em>'}]}]};
  await route.fulfill({response,json:data});
 });
 try{
  await open();
  await page.waitForFunction(()=>document.querySelector('#run-report')?.textContent.includes('이후 코드가 바뀜'));
  assert.ok((await page.locator('#run-report').textContent()).includes('Esc → 닫힘 <em>화면 문구</em>'));
  assert.equal(await page.locator('#run-report em').count(),0);
 }finally{await page.unroute(pattern);}
});
await step('수정을 요청한 뒤 멈추면 승인 대기 변경으로 되돌릴 수 있음',async()=>{
 board=(await json('collaboration/projects')).body.projects.find(p=>p.name==='QA 프로젝트');const first=(await json('collaboration/tasks')).body.tasks[0],roles=(await json('collaboration/tasks/'+first.id)).body.roles;
 task=(await json('collaboration/tasks','POST',{id:id(),board_id:board.id,title:'되돌리기 작업',goal:'ANSWER를 42로 바꾼다',roles})).body;
 assert.equal((await json('execution/flows/'+task.id,'POST',{id:flow,revision:task.revision,validation:['python3','-m','unittest','test_app'],max_retries:0})).status,200);
 const planned=await reach('awaiting_plan');await json('execution/flow-action/'+flow,'POST',{action:'plan',revision:planned.plan_revision,text:planned.plan,approve:true});
 const verified=await reach('awaiting_approval');
 await json('execution/flow-action/'+flow,'POST',{action:'revise',feedback:'주석을 추가해줘'});await json('execution/flow-action/'+flow,'POST',{action:'pause'});
 await open();await page.waitForSelector('#flow-callout [data-exit=restore]');
 if(shots)await page.screenshot({path:path.join(out,'restore.png'),fullPage:true});
 let status;for(let i=0;i<20&&status!==200;i++){status=await exit('되돌리기');if(status!==200)await page.waitForTimeout(500);}
 const back=await current();assert.deepEqual([back.status,back.verified_digest],['awaiting_approval',verified.verified_digest]);
});
await step('반영이 끊긴 작업은 원본과 맞는 선택만 받고 다시 반영할 수 있음',async()=>{
 const diff=(await json('execution/flow-diff/'+flow)).body,patch=path.join(temp,'change.patch');fs.writeFileSync(patch,diff.patch);interrupt(patch);
 await open();await page.waitForSelector('#flow-callout [data-exit=settle]');assert.equal(await page.locator('#flow-callout button').count(),3);
 if(shots)await page.screenshot({path:path.join(out,'settle.png'),fullPage:true});
 await page.setViewportSize({width:390,height:844});await page.waitForTimeout(300);assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
 if(shots)await page.screenshot({path:path.join(out,'settle-390.png'),fullPage:true});
 await page.setViewportSize({width:1440,height:900});
 assert.equal(await exit('원본에 반영됨'),409);await page.waitForFunction(()=>document.querySelector('#flow-error').textContent.includes('원본에 이 변경이 없습니다'));
 assert.equal(await exit('다시 반영 준비'),200);assert.equal((await current()).status,'awaiting_approval');
 await open('review');await page.waitForFunction(()=>!document.querySelector('#flow-diff')?.disabled);await page.click('#flow-diff');await page.waitForFunction(()=>!document.querySelector('#flow-apply').disabled);await page.click('#flow-apply');
 for(let i=0;i<100&&(await current()).status!=='applied';i++)await page.waitForTimeout(100);assert.equal((await current()).status,'applied');interrupt(patch);await open();await page.waitForSelector('#flow-callout [data-exit=settle]');
 assert.equal(await exit('원본에 반영됨'),200);assert.equal((await current()).status,'applied');
});
await step('가져온 규칙 초안을 버리면 새 작업이 다시 실행됨',async()=>{
 await page.goto(base+'/#project/'+board.id+'/method');await page.waitForSelector('#policy-import');
 const before=(await json('execution/policies?board='+board.id)).body;assert.equal(before.policy,null);assert.equal(before.pending_draft,false);
 await page.click('#policy-import');await page.waitForSelector('#policy-approval');await page.waitForSelector('#policy-discard');
 if(shots)await page.screenshot({path:path.join(out,'draft.png'),fullPage:true});
 await page.reload();await ready();await page.waitForSelector('#policy-discard');await page.click('#policy-discard');
 await page.waitForFunction(()=>document.querySelector('#policy-panel [role=status]')?.textContent.includes('초안을 버렸습니다'));
 assert.equal(await page.locator('#policy-discard').count(),0);assert.equal((await json('execution/policies?board='+board.id)).body.pending_draft,false);
});
await step('분업 통합 반영이 끊겨도 정리할 수 있고 하위 작업본은 프로젝트로 보이지 않음',async()=>{
 execFileSync('git',['-C',board.directory,'stash','--include-untracked']); // the temporary project, back to before the first task
 const roles=(await json('collaboration/tasks/'+task.id)).body.roles,parent=(await json('collaboration/tasks','POST',{id:id(),board_id:board.id,title:'분업 작업',goal:'ANSWER를 42로 바꾼다',roles})).body;
 const validation=['python3','-m','unittest','test_app'],made=await json('execution/graph-create','POST',{task_id:parent.id,nodes:[{id:'a',title:'하위 작업 A',goal:'ANSWER를 42로 바꾼다',files:['.'],depends_on:[],validation}],validation,max_parallel:1,max_replans:0,max_seconds:600});
 assert.equal(made.status,200,JSON.stringify(made.body));const graph=async()=>(await json('execution/graphs?task='+parent.id)).body.graphs[0];
 await page.goto(base+'/#task/'+parent.id+'/graph');await page.reload();await ready();
 await page.click('[data-graph-action=auto]');
 await page.waitForSelector('[data-graph-action=diff]',{timeout:50000});
 const state=await graph();
 assert.equal(state.autonomous,true);
 assert.equal(state.status,'awaiting_apply',state.error);
 const child=(await json('collaboration/tasks/'+state.nodes[0].task_id)).body,projects=(await json('collaboration/projects')).body.projects;assert.equal(projects.find(p=>p.id===child.board_id).kind,'worktree');
 execFileSync('python3',['-c',"import json,sqlite3,sys\ndb=sqlite3.connect(sys.argv[1],timeout=20)\nd=json.loads(db.execute('SELECT document FROM task_graphs WHERE id=?',(sys.argv[2],)).fetchone()[0])\nd.update(status='needs_review',error='반영 완료 여부를 확인하지 못했습니다.')\ndb.execute('UPDATE task_graphs SET document=? WHERE id=?',(json.dumps(d,ensure_ascii=False),sys.argv[2]))\ndb.commit()",database,state.id]);
 await page.goto(base+'/#task/'+parent.id+'/graph');await page.reload();await ready();const buttons=page.locator('[data-graph-action=settle]');await buttons.first().waitFor();
 assert.equal(await buttons.count(),3);assert.equal(await page.locator('[data-graph-action=cancel]').count(),0);
 assert.equal(await page.locator('#task-status').textContent(),'반영 상태 확인 필요');assert.ok(!/하위 작업 A|분업 통합 검증/.test(await page.locator('#side-projects').textContent()));
 if(shots)await page.screenshot({path:path.join(out,'graph.png'),fullPage:true});
 const press=async label=>{const [response]=await Promise.all([page.waitForResponse(r=>r.url().includes('/execution/graph-action')),buttons.filter({hasText:label}).click()]);return response.status();};
 assert.equal(await press('원본에 반영됨'),409);assert.equal(await press('다시 반영 준비'),200);
 await page.click('[data-graph-action=diff]');await page.click('[data-graph-action=apply]');await page.waitForFunction(()=>document.querySelector('[data-graph] h3')?.textContent==='전체 반영 완료');
 assert.equal((await graph()).status,'applied');assert.match(fs.readFileSync(path.join(board.directory,'app.py'),'utf8'),/42/);
 assert.equal((await json('execution/flows?task='+state.nodes[0].task_id)).body.flows[0].status,'applied');
});
await step('통합 반영 취소는 별도 확인을 받고 원본을 복구함',async()=>{
 page.once('dialog',dialog=>dialog.accept());
 await page.click('[data-graph-action=undo]');
 await page.waitForFunction(()=>document.querySelector('[data-graph] h3')?.textContent==='통합 반영 취소됨');
 assert.match(fs.readFileSync(path.join(board.directory,'app.py'),'utf8'),/ANSWER=0/);
});
await step('콘솔·페이지 오류 없음',async()=>{assert.equal(errors.join('\n'),'');});
}catch(e){results.push(['FAIL','실행 중단',e.message]);console.error(e);if(stderr)console.error(stderr.slice(-2000));}
finally{await browser?.close();await stop();fs.rmSync(temp,{recursive:true,force:true});
 const failed=results.filter(r=>r[0]!=='pass');fs.writeFileSync(path.join(out,'workspace-exits-smoke.json'),JSON.stringify({ran_at:new Date().toISOString(),cli:'stand-in CLI, no model is called',passed:results.length-failed.length,failed:failed.length,results},null,1));
 console.log('\n'+(results.length-failed.length)+' passed, '+failed.length+' failed');process.exit(failed.length?1:0);}
})();

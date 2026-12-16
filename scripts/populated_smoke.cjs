// The record board with cards in every state. Starts its own server on temporary data, so a running Kanban may stay on.
const {chromium}=require('../.local/browser-tools/node_modules/playwright');
const {spawn}=require('node:child_process'),{once}=require('node:events');
const fs=require('node:fs'),path=require('node:path'),os=require('node:os'),assert=require('node:assert/strict');
const root=path.resolve(__dirname,'..'),out=path.join(root,'.local','visual-qa'),temp=fs.realpathSync(fs.mkdtempSync(path.join(os.tmpdir(),'kanban-populated-')));
fs.mkdirSync(out,{recursive:true});
const code=`
import signal,sys
from pathlib import Path
from kanban.server import Server,handler
from kanban.store import Store
root=Path(sys.argv[1]);store=Store(root/'browser-qa.sqlite3');boards=[]
for name,title in (('alpha','QA · 디자인 시스템'),('beta','QA · 서비스 웹')):
 (root/name).mkdir();boards.append(store.create_board(title,str(root/name))['id'])
done=store.create_card(boards[0],'컴포넌트 라이브러리 정리','버튼과 입력 필드의 상태를 정리해주세요.','codex')['id']
store.update(done,status='running')
store.update(done,status='done',result='QA fixture: 접근성 검증 완료\\n<button>안전한 텍스트</button>',usage=dict(input_tokens=120,output_tokens=32),session_id='qa-session')
stopped=store.create_card(boards[0],'접근성 점검','','claude')['id']
store.update(stopped,status='interrupted',result='QA fixture: 사용자 중단')
store.create_card(boards[1],'<img src=x onerror=alert(1)> QA','QA: HTML 입력은 텍스트로 표시됩니다.','claude')
server=Server(('127.0.0.1',0),handler(store))
signal.signal(signal.SIGTERM,lambda *_:(_ for _ in ()).throw(KeyboardInterrupt()))
print('READY '+str(server.server_address[1]),flush=True)
try:server.serve_forever()
except KeyboardInterrupt:pass
finally:server.server_close()
`;
(async()=>{
 let output='',stderr='',browser;
 const server=spawn('python3',['-u','-c',code,temp],{cwd:root,env:{...process.env,KANBAN_DB:path.join(temp,'browser-qa.sqlite3')},stdio:['ignore','pipe','pipe']});server.stdout.on('data',b=>output+=b);server.stderr.on('data',b=>stderr+=b);
 try {
 for(let i=0;i<200&&!output.includes('READY');i++){if(server.exitCode!==null)throw Error(stderr);await new Promise(r=>setTimeout(r,50));}
 const ready=/READY (\d+)/.exec(output);assert.ok(ready,stderr);
 browser=await chromium.launch({executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome',headless:true});
 const ctx=await browser.newContext();
 // Copies are recorded in the page: the user's clipboard is never read or replaced.
 await ctx.addInitScript(()=>{window.copied=[];Object.defineProperty(navigator,'clipboard',{value:{writeText:async text=>{window.copied.push(text);}}});});
 const page=await ctx.newPage();
 const errors=[]; page.on('pageerror',e=>errors.push(e.message));
  await page.setViewportSize({width:1440,height:1000});
  await page.goto('http://127.0.0.1:'+ready[1]+'/kanban');
  const tasks=page.locator('.task'),count=async n=>{await page.waitForFunction(n=>document.querySelectorAll('.task').length===n,n);},close=()=>page.locator('#detail-dialog .close').click();
  // Every state has its place: finished work on its own, what never ran or was stopped under attention.
  await count(3);assert.equal(await page.locator('.done .task').count(),1);
  assert.deepEqual((await page.locator('.failed .task').allInnerTexts()).map(text=>/대기|중단/.exec(text)[0]).sort(),['대기','중단']);
  await page.screenshot({path:path.join(out,'board-desktop.png'),fullPage:true});
  await page.locator('.done .task').click();
  await page.locator('.detail-section-heading .small-button').click();
  assert.equal(await page.evaluate(()=>window.copied.at(-1)),'QA fixture: 접근성 검증 완료\n<button>안전한 텍스트</button>');
  assert(await page.locator('#toast').isVisible());
  await page.locator('.usage summary').click();const usage=await page.locator('.usage').innerText();assert.ok(usage.includes('120')&&usage.includes('qa-session'));
  await page.screenshot({path:path.join(out,'detail-desktop.png'),fullPage:true});await close();
  // What a user or a model wrote is text, never markup.
  await page.locator('.failed .task',{hasText:'대기'}).click();assert.ok((await page.locator('#detail-title').textContent()).includes('<img'));
  assert.equal(await page.locator('img[src=x]').count(),0);assert.equal(await page.locator('.detail-section-heading .small-button').count(),0);await close();
  await page.locator('[data-provider=codex]').click();await count(1);await page.locator('[data-provider=all]').click();await count(3);
  await page.locator('#projects .project',{hasText:'서비스 웹'}).click();await count(1);await page.reload();await count(1);
  await page.locator('#all-projects').click();await count(3);
  await page.locator('.done .task').click();await page.locator('#archive-card').click();await count(2);
  await page.locator('#archived').click();await count(1);await tasks.click();assert.equal(await page.locator('#archive-card').textContent(),'보관 해제');await page.locator('#archive-card').click();await count(0);
  await page.locator('#archived').click();await count(3);
  await page.setViewportSize({width:390,height:844});
  assert.ok(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));
  await page.screenshot({path:path.join(out,'board-mobile.png'),fullPage:true});
  await page.locator('.done .task').click();assert.ok(await page.evaluate(()=>{const r=document.querySelector('#detail-dialog').getBoundingClientRect();return r.left>=0&&r.right<=innerWidth;}));await close();
  assert.deepEqual(errors,[]);
  console.log('PASS states and columns, exact result copy, usage, escaped text, provider and project filters, archive and restore, mobile layout, no JS errors');
 } finally {
  if(browser)await browser.close();
  if(server.exitCode===null){const end=once(server,'exit');server.kill('SIGTERM');await end;}
  fs.rmSync(temp,{recursive:true,force:true});
 }
})().catch(e=>{console.error(e);process.exitCode=1});

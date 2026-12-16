// Runs only the isolated file:// UI prototype; never contacts the live app.
const { chromium } = require('../.local/browser-tools/node_modules/playwright');
const assert = require('node:assert/strict');
const path = require('node:path');
const {pathToFileURL} = require('node:url');
const fs = require('node:fs');
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 try{
 const context=await browser.newContext({viewport:{width:1440,height:1000}});
 const page=await context.newPage(); const errors=[],network=[];
 page.on('pageerror',e=>errors.push(e.message));page.on('request',r=>{if(/^https?:/.test(r.url()))network.push(r.url());});
 const base=pathToFileURL(path.resolve(__dirname,'../docs/workspace-ui.html')).href;
 const out=path.resolve(__dirname,'../.local/workspace-ui-qa');fs.mkdirSync(out,{recursive:true});
 await page.goto(base);await page.locator('.home-create').waitFor();
 const routes=['home','new','stage/login','chat/login','review/search','runs/login','projects','project/moa','kanban','record/login','terminal','archive','team','computers','integrations','storage'];
 const go=async r=>{await page.evaluate(r=>location.hash=r,r);await page.waitForFunction(r=>document.querySelector('main')?.dataset.route===r,r);};
 const problems=[];
 for(const [width,height] of [[1366,768],[1440,900],[1920,1080],[2560,1440],[1024,1000],[768,1000],[390,1000]]){
  await page.setViewportSize({width,height});
  for(const r of routes){await go(r);assert.equal(await page.locator('.preview-footer').count(),1,r);const overflow=await page.evaluate(()=>({width:innerWidth,scroll:document.documentElement.scrollWidth}));if(overflow.scroll>width+1)problems.push({route:r,width,scroll:overflow.scroll});}
 }
 assert.deepEqual(problems,[],'horizontal page overflow');
 await page.setViewportSize({width:1440,height:1000});await go('home');
 for(const r of ['home','stage/login','review/search','new','kanban','team','terminal']){await go(r);await page.screenshot({path:path.join(out,r.replace('/','-')+'.png'),fullPage:r!=='home',animations:'disabled'});}
 // Home creates tasks in a modal without losing the selected project.
 await go('home');
 assert.equal(await page.locator('.segmented').count(),0);
 assert.equal(await page.locator('#home-composer').count(),0);
 await page.locator('[data-filter="attention"]').click();assert.equal(await page.locator('.task-card:visible').count(),3);
 await page.locator('[data-filter="done"]').click();assert.equal(await page.locator('.task-card:visible').count(),1);
 await page.locator('[data-filter="all"]').click();assert.equal(await page.locator('.task-card:visible').count(),5);
 await page.locator('[data-home-project]').selectOption('notes');assert.equal(await page.locator('.task-card:visible').count(),2);
 assert.equal(await page.locator('[data-filter="all"] strong').innerText(),'2');
 assert((await page.locator('.home-create').innerText()).includes('노트랩'));
 assert(!(await page.locator('.right-rail').innerText()).includes('모아 스토어'));
 await page.locator('[data-home-project]').selectOption('moa');
 await page.locator('[data-action="home-new"]').click();
 assert(await page.locator('dialog #new-form').isVisible());assert(page.url().endsWith('#home'));
 assert.equal(await page.locator('#new-form [name="project"]').inputValue(),'moa');
 const goal=page.locator('#new-form textarea[name="goal"]');
 await goal.fill('첫 줄');await goal.press('End');await goal.press('Shift+Enter');await goal.press('a');assert.equal(await goal.inputValue(),'첫 줄\na');
 await goal.press('Enter');assert(page.url().endsWith('#home'));assert(await page.locator('dialog').isVisible());
 const draft=await goal.inputValue();
 await page.locator('#new-form [data-action="add-project"]').click();
 await page.keyboard.press('Escape');assert.equal(await goal.inputValue(),draft);
 await page.locator('#new-form [data-action="add-project"]').click();
 await page.locator('dialog [name="name"]').fill('모달 프로젝트');await page.locator('dialog [name="path"]').fill('~/Projects/modal');await page.locator('dialog button[type="submit"]').click();
 assert.equal(await goal.inputValue(),draft);assert.equal(await page.locator('#new-form [name="project"] option:checked').innerText(),'모달 프로젝트');
 for(const width of [1366,1920,390]){await page.setViewportSize({width,height:768});const box=await page.locator('dialog').boundingBox();assert(box.width<=width);assert(box.height<=748);assert(await goal.evaluate(el=>el.getBoundingClientRect().height>=170));}
 await page.setViewportSize({width:1366,height:768});await page.locator('dialog').evaluate(el=>el.scrollTop=0);await page.screenshot({path:path.join(out,'new-task-modal.png')});
 await page.setViewportSize({width:1440,height:1000});
 await page.locator('#new-form [name="project"]').selectOption('notes');assert((await page.locator('.sticky-summary').innerText()).includes('노트랩'));
 await page.locator('#new-form [name="title"]').fill('검증용 새 작업');await page.locator('[data-action="save-task"]').click();await page.locator('.home-create').waitFor();assert((await page.locator('#home-list').innerText()).includes('검증용 새 작업'));assert(!(await page.locator('dialog').isVisible()));
 await page.getByRole('link',{name:'검증용 새 작업',exact:true}).click();await page.locator('[data-action="start-ready"]').click();await page.waitForFunction(()=>location.hash.startsWith('#preparation/'));await page.locator('[data-prep-continue]').click();await page.locator('[data-action="edit-plan"]').click();await page.locator('dialog textarea').fill('모바일 접근성을 추가로 확인');await page.locator('dialog button[type="submit"]').click();assert((await page.locator('main').innerText()).includes('모바일 접근성을 추가로 확인'));
 await page.locator('[data-action="approve-plan"]').click();assert.equal(await page.locator('.node.active').count(),1);
 // Quota handoff preserves role and effort; model options follow the tool.
 await go('stage/index');await page.locator('.callout [data-action="model"]').click();await page.locator('dialog [name="code-tool"]').selectOption('codex');await page.locator('dialog [name="code-model"]').selectOption('GPT-6.1 Astra');await page.locator('dialog [name="code-effort"]').selectOption('높음');await page.locator('dialog button[type="submit"]').click();assert((await page.locator('.pipeline-side').innerText()).includes('높음'));assert.equal(await page.locator('.node.active').count(),1);
 // Questions append to the same conversation, escaped as text.
 await go('chat/login');await page.locator('#chat-form textarea').fill('<b>검증 질문</b>');await page.locator('#chat-form button[type="submit"]').click();assert((await page.locator('.chat-thread').innerText()).includes('<b>검증 질문</b>'));
 // Review is unavailable while still running, and explicitly applied when ready.
 await go('review/login');assert.equal(await page.locator('[data-action="apply"]').count(),0);
 await go('review/search');await page.locator('[data-action="file"]').nth(1).click();assert((await page.locator('.diff-head').innerText()).includes('Products.tsx'));await page.locator('[data-action="apply"]').click();await page.locator('[data-action="confirm-apply"]').click();assert((await page.locator('.callout').innerText()).includes('원본에 반영했습니다'));
 // Basic team settings do not rewrite an existing collaboration.
 await go('team');await page.locator('[name="code-tool"]').selectOption('ollama');await page.locator('#team-form button[type="submit"]').click();await go('stage/login');assert((await page.locator('.node').nth(1).innerText()).includes('Codex'));await go('new');assert.equal(await page.locator('[name="code-tool"]').inputValue(),'ollama');
 // Project registration keeps the draft and appears in kanban filters.
 await page.locator('[data-action="add-project"]').click();await page.locator('dialog [name="name"]').fill('테스트 프로젝트');await page.locator('dialog [name="path"]').fill('~/Projects/test');await page.locator('dialog button[type="submit"]').click();assert.equal(await page.locator('#new-form [name="project"] option:checked').innerText(),'테스트 프로젝트');await go('kanban');assert((await page.locator('[data-record-project]').innerText()).includes('테스트 프로젝트'));
 // Completed work can be archived and restored.
 await go('runs/readme');await page.locator('[data-action="archive-task"]').click();await page.locator('[data-action="restore"][data-task="readme"]').click();assert.equal(await page.locator('[data-action="restore"][data-task="readme"]').count(),0);
 // Partial cleanup leaves other eligible and all protected rows intact.
 await go('storage');await page.locator('[data-storage-id="readme"]').check();await page.locator('[data-action="clean-storage"]').click();await page.locator('[data-action="confirm-clean"]').click();assert.equal(await page.locator('[data-storage-id="readme"]').count(),0);assert.equal(await page.locator('[data-storage-id="old"]').count(),1);assert(await page.locator('[data-storage-id="login"]').isDisabled());
 // Terminal accepts fake input only, without fetching or executing it.
 await go('terminal');await page.locator('[data-terminal-form]').first().locator('input').fill('pwd');await page.locator('[data-terminal-form]').first().locator('button').click();assert((await page.locator('.terminal-output').first().innerText()).includes('~/Projects/'));await page.locator('[data-action="split"]').click();assert.equal(await page.locator('.terminal-screen').count(),2);
 // Filters, keyboard dialog escape, mobile navigation and reduced motion.
 await go('home');await page.locator('[data-search-input="home"]').fill('없는 결과 xyz');assert.equal(await page.locator('.task-card:visible').count(),0);assert(await page.locator('.filter-empty').isVisible());await page.keyboard.press('Meta+k');assert(await page.locator('dialog').isVisible());await page.keyboard.press('Escape');assert(!(await page.locator('dialog').isVisible()));
 await page.setViewportSize({width:390,height:844});await go('stage/login');await page.locator('.menu-toggle').click();assert(await page.locator('#nav').isVisible());await page.locator('#nav a[href="#team"]').click();await page.waitForFunction(()=>document.querySelector('main').dataset.route==='team');assert(!(await page.locator('#sidebar').evaluate(el=>el.classList.contains('open'))));await page.waitForFunction(()=>document.querySelector('#sidebar').getBoundingClientRect().right<=0);await page.evaluate(()=>document.querySelector('#toast').hidden=true);await page.screenshot({path:path.join(out,'mobile-team.png'),fullPage:true,animations:'disabled'});
 await page.emulateMedia({reducedMotion:'reduce'});await go('stage/login');assert.equal(await page.locator('.node.active .node-symbol').evaluate(el=>getComputedStyle(el,'::after').animationName),'orbit');await page.screenshot({path:path.join(out,'mobile-stage.png'),fullPage:true,animations:'disabled'});
 await page.setViewportSize({width:1366,height:768});await go('home');await page.locator('[data-action="home-new"]').click();await page.keyboard.press('Escape');assert(!(await page.locator('dialog').isVisible()));assert(await page.locator('[data-action="home-new"]').evaluate(el=>el===document.activeElement));
 await page.locator('[data-action="home-new"]').click();await page.locator('#new-form [name="project"]').selectOption('moa');await page.locator('#new-form button[type="submit"]').click();await page.waitForFunction(()=>location.hash.startsWith('#preparation/work-'));assert(!(await page.locator('dialog').isVisible()));
 assert.deepEqual(errors,[],'browser errors');assert.deepEqual(network,[],'prototype must not call network');
 console.log(JSON.stringify({ok:true,routes:routes.length,viewports:7,flows:14,networkRequests:network.length,screenshots:out}));
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});

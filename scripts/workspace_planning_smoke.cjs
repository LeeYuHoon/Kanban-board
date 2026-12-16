// P1 prototype acceptance. Does not access any live project or model.
const {chromium}=require('../.local/browser-tools/node_modules/playwright');
const assert=require('node:assert/strict');
const path=require('node:path');
require('node:fs').mkdirSync(path.resolve(__dirname,'../.local/workspace-ui-qa'),{recursive:true});
const {pathToFileURL}=require('node:url');
(async()=>{
 const browser=await chromium.launch({headless:true,executablePath:'/Applications/Google Chrome.app/Contents/MacOS/Google Chrome'});
 try{
 const page=await browser.newPage();const errors=[],network=[];
 page.on('pageerror',e=>{errors.push(e.message);console.error(e.message)});page.on('request',r=>{if(/^https?:/.test(r.url()))network.push(r.url());});
 await page.goto(pathToFileURL(path.resolve(__dirname,'../docs/workspace-ui.html')).href);
 const go=async r=>{await page.evaluate(r=>location.hash=r,r);await page.waitForFunction(r=>document.querySelector('main').dataset.route===r,r);};
 const click=a=>page.locator(`[data-planning="${a}"]`).click();
 const tab=t=>page.locator(`[data-tab="${t}"]`).click();
 for(const [width,height] of [[1366,768],[1440,900],[1920,1080],[2560,1440]]){
  await page.setViewportSize({width,height});
  await go('method/moa');await click('import');assert(await page.locator('#rule-resolution').isVisible());
  await click('new');assert(await page.locator('#new-form button[type="submit"]').isDisabled());await page.keyboard.press('Escape');
  await page.locator('#rule-resolution').selectOption('항상 관련 테스트 실행');await click('resolve');
  await go('toolbox/moa');await tab('active');await click('missing');
  await go('method/moa');await click('new');assert(await page.locator('#new-form button[type="submit"]').isDisabled());await page.keyboard.press('Escape');
  await go('toolbox/moa');await click('delegate');await tab('recommended');await click('queue');assert((await page.locator('main').innerText()).includes('대기 · 시험 목록'));
  await click('trial');assert((await page.locator('main').innerText()).includes('10/10'));
  await tab('updates');await click('update');
  await go('method/moa');await click('new');assert(await page.locator('#new-form button[type="submit"]').isDisabled());await page.keyboard.press('Escape');
  await go('toolbox/moa');await click('restore');
  assert((await page.locator('main').innerText()).includes('복구 완료'));
  await go('method/moa');await click('new');assert(await page.locator('#new-form button[type="submit"]').isEnabled());
  await page.locator('[name="code-effort"]').selectOption('높음');await page.locator('[name="goal"]').fill('규칙 설정 중 유지할 목표');await click('configure');await click('new');assert.equal(await page.locator('[name="goal"]').inputValue(),'규칙 설정 중 유지할 목표');assert.equal(await page.locator('[name="code-effort"]').inputValue(),'높음');
  if(width===1366)await page.screenshot({path:path.resolve(__dirname,'../.local/workspace-ui-qa/planning-modal.png')});
  const box=await page.locator('dialog').boundingBox();assert(box.height<=height&&box.width<=width);
  await page.keyboard.press('Escape');
  for(const route of ['method/moa','toolbox/moa']){await go(route);if(route==='method/moa'&&width===1366)await page.screenshot({path:path.resolve(__dirname,'../.local/workspace-ui-qa/planning-method.png'),fullPage:true});assert.equal(await page.locator('.preview-footer').count(),1);assert(await page.evaluate(()=>document.documentElement.scrollWidth<=innerWidth));}
  await page.screenshot({path:path.resolve(__dirname,`../.local/workspace-ui-qa/planning-${width}.png`),fullPage:true});
 }
 // Project state is isolated, and reload retains the tab's examples.
 await go('method/notes');assert((await page.locator('main').innerText()).includes('v1'));
 await page.reload();await page.locator('[data-planning="import"]').waitFor();
 await go('method/moa');await click('new');await page.locator('#new-form button[type="submit"]').click();await page.waitForFunction(()=>location.hash.startsWith('#preparation/work-'));
 const config=await page.evaluate(()=>JSON.parse(sessionStorage.getItem('workspace-ui-v1')).tasks[0].configuration);assert.equal(config.delegated,true);assert.equal(config.conflict,false);
 assert.deepEqual(errors,[]);assert.deepEqual(network,[]);console.log(JSON.stringify({ok:true,viewports:4,flows:['conflict','delegation','comparison','rollback','draft','snapshot'],networkRequests:0}));
 }finally{await browser.close();}
})().catch(e=>{console.error(e);process.exitCode=1;});

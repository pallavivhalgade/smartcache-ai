/* Browser QA only. Install optional tools under .pytest_cache/ui-tools;
 * application dependencies stay unchanged. Real generation routes are blocked.
 */
const path = require('node:path');
const fs = require('node:fs');
const assert = require('node:assert/strict');
const {chromium} = require('../.pytest_cache/ui-tools/node_modules/playwright');
const AxeBuilder = require('../.pytest_cache/ui-tools/node_modules/@axe-core/playwright').default;
const base = process.env.UI_REVIEW_URL || 'https://smartcache-ai-five.vercel.app';
const label = process.env.UI_REVIEW_LABEL || 'baseline';
const output = path.resolve('evaluation', `ui-review-${label}`);
fs.mkdirSync(output, {recursive:true});
const localAssets=process.env.UI_REVIEW_LOCAL_ASSETS==='1';
const report = {url:base, localAssets, real_provider_calls:0, checks:[], layouts:[], accessibility:[], browserErrors:[], interceptedGenerationRequests:0};
const note = (name, passed, details) => report.checks.push({name,passed,details});
let page, browser;
async function check(name, action) {
  try { await action(); note(name,true); }
  catch(error) { note(name,false,error.message.slice(0,600)); }
}
async function layout(name) {
  const data = await page.evaluate(() => ({viewport:innerWidth, documentWidth:document.documentElement.scrollWidth,
    overflow:[...document.querySelectorAll('body *')].filter(node => {
      const box=node.getBoundingClientRect(), css=getComputedStyle(node);
      return box.width && box.height && css.visibility!=='hidden' && box.right>innerWidth+1 && !node.closest('.table-wrap,nav');
    }).slice(0,10).map(node => ({tag:node.tagName,id:node.id,class:node.className.baseVal ?? node.className}))}));
  report.layouts.push({name,...data});
  note(`No document overflow: ${name}`,data.documentWidth<=data.viewport+1,data);
}
async function audit(name) {
  const result=await new AxeBuilder({page}).withTags(['wcag2a','wcag2aa','wcag21aa']).analyze();
  report.accessibility.push({name,passes:result.passes.length,incomplete:result.incomplete.length,
    violations:result.violations.map(item => ({id:item.id,impact:item.impact,description:item.description,
      nodes:item.nodes.map(node => ({target:node.target,summary:node.failureSummary}))}))});
}
async function ask(question) {
  await page.locator('#question').fill(question);
  await page.locator('#submit').click();
  await page.waitForFunction(() => document.querySelector('#result').getAttribute('aria-busy')!=='true');
}
async function nav(view) { await page.locator(`.nav-item[data-view="${view}"]`).click(); }
async function capture(name) {
  await page.evaluate(()=>{document.activeElement?.blur(); window.scrollTo(0,0);});
  await page.screenshot({path:path.join(output,name+'.png'),fullPage:true});
}
(async()=>{
 try {
  browser=await chromium.launch({executablePath:'C:/Program Files/Google/Chrome/Application/chrome.exe',headless:true});
  const context=await browser.newContext({viewport:{width:1440,height:1000},reducedMotion:'reduce'});
  page=await context.newPage();
  page.on('pageerror',error=>report.browserErrors.push(error.message));
  if(localAssets) {
    const files={'/':'index.html','/static/app.js':'app.js','/static/preview.mjs':'preview.mjs','/static/workspaces.mjs':'workspaces.mjs','/static/benchmark.mjs':'benchmark.mjs','/static/style.css':'style.css'};
    await page.route('**/*',async route=>{
      const file=files[new URL(route.request().url()).pathname];
      if(file) await route.fulfill({response:await route.fetch(),body:fs.readFileSync(path.resolve('app/web',file))});
      else await route.fallback();
    });
  }
  // Even a mistaken click cannot spend model allowance in this test.
  let simulated=null;
  const generationRoutes=new RegExp('^'+base.replace(/[.*+?^${}()|[\]\\]/g,'\\$&')+'/(?:demo/ask|ask)$');
  await page.route(generationRoutes,async route=>{
    report.interceptedGenerationRequests++;
    if(simulated) await route.fulfill(simulated);
    else await route.abort('blockedbyclient');
  });
  await page.goto(base,{waitUntil:'networkidle'});
  await page.waitForFunction(()=>document.querySelector('#mode-pill').textContent.includes('Northstar'));
  await check('Keyless cloud demo is ready',async()=>{
    assert.match(await page.locator('#notice-text').innerText(),/Cloud hosted/);
    assert.equal(await page.locator('#connect-dialog').isVisible(),false);
    assert.equal(await page.locator('[data-company="harbor"]').isEnabled(),true);
  });
  await nav('overview'); await layout('desktop-overview'); await audit('desktop-overview');
  await nav('evaluation'); await layout('desktop-evaluation'); await audit('desktop-evaluation');
  await nav('playground');
  await layout('desktop-playground'); await audit('desktop-playground');
  await capture('desktop');
  await check('Required question blocks empty submission',async()=>{
    await page.locator('#question').fill(''); await page.locator('#submit').click();
    assert.equal(await page.locator('#question').evaluate(node=>node.validity.valueMissing),true);
    assert.equal(report.interceptedGenerationRequests,0);
  });
  await check('Harbor uses its own policy and repeats from PostgreSQL',async()=>{
    await page.locator('[data-company="harbor"]').click();
    await ask('How do I return unworn shoes?');
    assert.match(await page.locator('#result .answer-text').innerText(),/14 days/);
    await ask('How do I return unworn shoes?');
    assert.match(await page.locator('#result').innerText(),/Exact match/);
    assert.equal(await page.locator('#metric-calls-made').innerText(),'0');
    assert.equal(await page.locator('#metric-tokens-used').innerText(),'0');
    assert.equal(await page.locator('#metric-calls-saved').innerText(),'0');
    await capture('harbor');
  });
  await check('Company histories and metrics stay separate',async()=>{
    await page.locator('[data-company="northstar"]').click();
    assert.equal(await page.locator('#metric-requests').innerText(),'0');
    assert.doesNotMatch(await page.locator('#recent-activity').innerText(),/14 days/);
    await page.locator('[data-company="harbor"]').click();
    assert.equal(await page.locator('#metric-requests').innerText(),'2');
    await nav('activity');
    assert.equal(await page.locator('#all-activity tbody tr').count(),2);
    await page.locator('#clear-history').click();
    assert.equal(await page.locator('#metric-requests').innerText(),'0');
    await page.locator('[data-company="northstar"]').click();
  });
  await check('Live PostgreSQL comparison verifies separate tenants',async()=>{
    await nav('isolation');
    await page.locator('#compare-companies').click();
    await page.waitForFunction(()=>document.querySelector('#comparison-result').getAttribute('aria-busy')==='false');
    assert.match(await page.locator('#northstar-policy').innerText(),/30 days/);
    assert.match(await page.locator('#harbor-policy').innerText(),/14 days/);
    assert.doesNotMatch(await page.locator('#comparison-result').innerText(),/could not be verified/);
    await page.locator('#compare-companies').click();
    await page.waitForFunction(()=>document.querySelector('#comparison-result').getAttribute('aria-busy')==='false');
    assert.match(await page.locator('#northstar-cache').innerText(),/Own-company exact cache hit/);
    assert.match(await page.locator('#harbor-cache').innerText(),/Own-company exact cache hit/);
    await page.locator('#check-isolation').click();
    await page.waitForFunction(()=>document.querySelector('#isolation-result').getAttribute('aria-busy')==='false');
    assert.equal(await page.locator('#isolation-result li').count(),4);
    await capture('isolation');
  });
  for(const view of ['activity','analytics','guide','isolation']){
    await nav(view); await layout(`desktop-${view}`); await audit(`desktop-${view}`);
  }
  await nav('playground');
  await check('Simulated quota block shows zero usage and retry guidance',async()=>{
    simulated={status:429,contentType:'application/json',headers:{'X-SmartCache-Usage-Status':'not_started','X-SmartCache-LLM-Calls':'0','X-SmartCache-Error-Code':'generation_minute_limit','Retry-After':'30'},body:JSON.stringify({detail:'Fictional browser-test quota block'})};
    await ask('How do I return unworn shoes?');
    assert.match(await page.locator('#result').innerText(),/AI limit reached/);
    assert.match(await page.locator('#result').innerText(),/30 seconds/);
    assert.equal(await page.locator('#metric-calls-made').innerText(),'0');
    assert.equal(await page.locator('#metric-tokens-used').innerText(),'0');
    await capture('quota-simulated');
    await audit('quota-message');
  });
  await check('Simulated upstream failure retains unknown usage',async()=>{
    simulated={status:503,contentType:'application/json',body:JSON.stringify({detail:'Fictional provider failure'})};
    await ask('How do I reset my password?');
    assert.match(await page.locator('#recent-activity').innerText(),/Unknown/);
    assert.equal(await page.locator('#metric-calls-made').innerText(),'—');
  });
  await check('Offline preview exercises fresh, exact and semantic examples',async()=>{
    await page.locator('#notice-action').click();
    await ask('How do I return unworn shoes?');
    assert.match(await page.locator('#result').innerText(),/Fresh answer/);
    await ask('How do I return unworn shoes?');
    assert.match(await page.locator('#result').innerText(),/Exact match/);
    await ask('What is the process for returning shoes I have not worn?');
    assert.match(await page.locator('#result').innerText(),/Semantic match/);
    assert.equal(await page.locator('#metric-calls-made').innerText(),'—');
    assert.match(await page.locator('#result').innerText(),/Preview example/);
  });
  await check('Chat treats HTML as plain text',async()=>{
    await ask('<img src=x onerror="window.unsafeExecuted=true">');
    assert.equal(await page.evaluate(()=>Boolean(window.unsafeExecuted)),false);
    assert.equal(await page.locator('#result img').count(),0);
  });
  await page.locator('#notice-action').click();
  await check('Simulated fresh answer and exact hit report actual usage separately from savings',async()=>{
    const answer='Unworn standard shoes can be returned within 30 days of delivery. Open Orders, select the item, and choose Return. Final-sale items are excluded.';
    const reply={answer,model:'browser-test-only',cache_status:'miss',response_origin:'llm',elapsed_ms:700,request_id:'fictional-browser-test',llm_calls:1,llm_calls_saved:0,estimated_tokens_saved:0,usage:{input_tokens:400,output_tokens:118,total_tokens:518}};
    simulated={status:200,contentType:'application/json',body:JSON.stringify(reply)};
    await page.locator('#question').fill('How do I return unworn shoes?');
    await page.locator('#question').press('Control+Enter');
    await page.waitForFunction(()=>document.querySelector('#result').getAttribute('aria-busy')!=='true');
    assert.equal(await page.locator('#metric-calls-made').innerText(),'1');
    assert.equal(await page.locator('#metric-tokens-used').innerText(),'518');
    await page.locator('#result summary').click();
    await audit('fresh-answer-details');
    simulated={status:200,contentType:'application/json',body:JSON.stringify({...reply,cache_status:'exact_hit',response_origin:'cache',elapsed_ms:200,llm_calls:0,llm_calls_saved:1,estimated_tokens_saved:518,usage:null})};
    await ask('How do I return unworn shoes?');
    assert.equal(await page.locator('#metric-calls-made').innerText(),'1');
    assert.equal(await page.locator('#metric-tokens-used').innerText(),'518');
    assert.equal(await page.locator('#metric-calls-saved').innerText(),'1');
    assert.equal(await page.locator('#metric-hits').innerText(),'1');
    await audit('exact-answer');
  });
  await check('History rows reopen the matching answer',async()=>{
    await nav('activity');
    await page.locator('#all-activity .activity-question').first().click();
    assert.equal(await page.locator('#view-playground').isVisible(),true);
    assert.match(await page.locator('#result').innerText(),/Exact match/);
  });
  await check('Copy control writes only the selected answer',async()=>{
    await page.evaluate(()=>Object.defineProperty(navigator,'clipboard',{configurable:true,value:{writeText:async text=>{window.copiedAnswer=text;}}}));
    await page.locator('#copy-answer').click();
    assert.equal(await page.evaluate(()=>window.copiedAnswer),await page.locator('#result .answer-text').innerText());
  });
  await check('Keyboard skip link reaches main content',async()=>{
    await page.locator('.skip').focus(); await page.keyboard.press('Enter');
    assert.equal(await page.evaluate(()=>document.activeElement.id),'content');
  });
  await page.locator('#question').fill('');
  await page.waitForFunction(()=>document.querySelector('#toast').hidden);
  for(const width of [1280,768,390,320]){
    await page.setViewportSize({width,height:900});
    for(const view of ['overview','playground','activity','analytics','evaluation','guide','isolation']){
      await nav(view); await layout(`${width}-${view}`);
    }
    await nav('playground');
    await capture(`width-${width}`);
    if(width===390) await audit('mobile-playground');
  }
  await check('No unhandled browser JavaScript errors',async()=>assert.deepEqual(report.browserErrors,[]));
  await check('Sensitive keys and requests are absent from browser storage',async()=>{
    const data=await page.evaluate(()=>({local:Object.keys(localStorage),session:Object.keys(sessionStorage)}));
    assert.deepEqual(data,{local:[],session:[]});
  });
 } catch(error){ note('Browser review completes',false,error.message); }
 finally {
   report.summary={passed:report.checks.filter(x=>x.passed).length,failed:report.checks.filter(x=>!x.passed).length,
     accessibilityViolationOccurrences:report.accessibility.reduce((n,x)=>n+x.violations.length,0)};
   fs.writeFileSync(path.join(output,'report.json'),JSON.stringify(report,null,2)+'\n');
   console.log(JSON.stringify({output,...report.summary,failedChecks:report.checks.filter(x=>!x.passed),
     accessibility:report.accessibility.map(x=>({name:x.name,violations:x.violations.map(v=>({id:v.id,nodes:v.nodes.length}))})),real_provider_calls:0},null,2));
   if(browser) await browser.close();
   if(report.summary.failed || report.summary.accessibilityViolationOccurrences) process.exitCode=1;
 }
})();

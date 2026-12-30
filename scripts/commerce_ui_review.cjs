/* Requires optional Playwright and a locally installed browser. No API call. */
const { chromium, firefox, webkit } = require('playwright');
const assert = require('node:assert/strict');
const http = require('node:http');
const fs = require('node:fs');
const path = require('node:path');
const browserName=process.env.UI_BROWSER||'chromium';
const report={browser:browserName,real_provider_calls:0,checks:[]};
const assets=path.join(__dirname,'../app/web');
const types={'.html':'text/html','.js':'text/javascript','.mjs':'text/javascript','.css':'text/css'};
const server=http.createServer((req,res)=>{
  const url=new URL(req.url,'http://localhost');
  if(url.pathname==='/demo/config'){
    res.writeHead(200,{'Content-Type':'application/json'});res.end(JSON.stringify({enabled:false}));return;
  }
  const name=url.pathname==='/'?'index.html':url.pathname.startsWith('/static/')?url.pathname.slice(8):'';
  if(!name || !/^[a-zA-Z0-9_.-]+$/.test(name) || !fs.existsSync(path.join(assets,name))){res.writeHead(404);res.end();return;}
  res.writeHead(200,{'Content-Type':types[path.extname(name)]||'application/octet-stream'});res.end(fs.readFileSync(path.join(assets,name)));
});
(async()=>{
 let browser;
 try {
  await new Promise(resolve=>server.listen(0,'127.0.0.1',resolve));
  const base='http://127.0.0.1:'+server.address().port;
  const engines={chromium,firefox,webkit,msedge:chromium};
  assert.ok(engines[browserName], 'Unsupported UI_BROWSER');
  browser=await engines[browserName].launch({headless:true,
    ...(browserName==='msedge'?{channel:'msedge'}:{}),
    ...(browserName==='chromium'&&process.env.CHROMIUM_PATH?{executablePath:process.env.CHROMIUM_PATH}:{}),
    ...(['chromium','msedge'].includes(browserName)?{args:['--no-sandbox']}: {})});
  for(const [label,width,height] of [['desktop',1440,900],['tablet',768,1024],['mobile',390,844]]){
    const page=await browser.newPage({viewport:{width,height},hasTouch:browserName!=="firefox"&&label!=="desktop",deviceScaleFactor:label==="mobile"?3:1,...(browserName!=="firefox"?{isMobile:label==="mobile"}:{})});
    const errors=[];page.on('pageerror',e=>errors.push(e.message));
    await page.route('**/*',route=>route.request().url().startsWith(base)?route.continue():route.abort());
    await page.goto(base);
    await page.locator('.nav-item[data-view="evaluation"]').click();
    await page.locator('#commerce-eval-summary').waitFor({state:'visible'});
    assert.match(await page.locator('#commerce-eval-summary').innerText(),/300 \/ 300/);
    assert.match(await page.locator('#commerce-eval-summary').innerText(),/40 \/ 40/);
    report.checks.push({name:label+' summary and charts',passed:true});
    const widths=await page.evaluate(()=>({viewport:innerWidth,document:document.documentElement.scrollWidth}));
    assert.ok(widths.document<=widths.viewport+1,JSON.stringify(widths));
    report.checks.push({name:label+' no document overflow',passed:true,...widths});
    if(label!=='desktop'&&browserName!=='firefox') assert.ok(await page.evaluate(()=>navigator.maxTouchPoints>0),browserName+' touch emulation');
    await page.locator('#eval-threshold').selectOption('0.9');
    assert.match(await page.locator('#eval-chart').innerText(),/Reviewed-policy gate/);
    report.checks.push({name:label+' existing MiniLM threshold control',passed:true});
    assert.deepEqual(errors,[]);
    report.checks.push({name:label+' no browser JS errors',passed:true});
    await page.close();
  }
 } catch(e){report.checks.push({name:'UI test failure',passed:false,reason:e.message.split('\n')[0]});process.exitCode=1;}
 finally {
  if(browser) await browser.close();
  server.close();
  fs.writeFileSync(path.join(__dirname,'../evaluation/commerce_ui_report_'+browserName+'.json'),JSON.stringify(report,null,2)+'\n');
  console.log(JSON.stringify(report,null,2));
 }
})();

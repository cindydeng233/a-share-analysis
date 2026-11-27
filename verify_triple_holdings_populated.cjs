const {chromium}=require('C:/Users/Administrator/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('fs');
(async()=>{
 const browser=await chromium.launch({channel:'msedge',headless:true});
 const page=await browser.newPage({viewport:{width:1440,height:1000}});
 await page.setContent(fs.readFileSync('page_check_triple_holdings.html','utf8'));
 await page.locator('#triple-holdings').evaluate((e,html)=>{e.outerHTML=html},fs.readFileSync('reports/triple-holdings-layout-test.html','utf8'));
 const forms=JSON.parse(fs.readFileSync('reports/triple-holdings-add-test.json','utf8'));
 await page.locator('.tv-add').evaluateAll((es,forms)=>es.forEach((e,i)=>e.outerHTML=forms[i]),forms);
 for(const width of [1440,1024,700,375]){
  await page.setViewportSize({width,height:1000});
  for(const expanded of [false,true]){
   await page.locator('#triple-holdings details, .tv-add').evaluateAll((es,open)=>es.forEach(e=>e.open=open),expanded);
   const metrics=await page.locator('#triple-holdings').evaluate(e=>({width:e.clientWidth,scroll:e.scrollWidth,ok:e.scrollWidth<=e.clientWidth+1}));
   console.log('Populated',width,'expanded',expanded,metrics);
   if(!metrics.ok)throw Error('Holding overflow');
   const add=await page.locator('.tv-add').evaluateAll(es=>es.map(e=>({width:e.clientWidth,scroll:e.scrollWidth})).filter(e=>e.scroll>e.width+1));
   if(add.length)throw Error('Form overflow '+JSON.stringify(add));
  }
  await page.locator('.tv-add button').first().click();
  const dialog=page.locator('dialog[open]');
  console.log('Dialog',width,await dialog.evaluate(e=>({width:e.clientWidth,scroll:e.scrollWidth})));
  if(!(await dialog.evaluate(e=>e.scrollWidth<=e.clientWidth+1)))throw Error('Dialog overflow');
  await dialog.getByRole('button',{name:'取消'}).click();
 }
 await page.setViewportSize({width:1440,height:1000});
 await page.locator('#triple-holdings details').evaluateAll(es=>es.forEach(e=>e.open=false));
 await page.locator('#triple-holdings').screenshot({path:'reports/triple-holdings-layout-test.png'});
 await browser.close();
})().catch(e=>{console.error(e);process.exit(1)});

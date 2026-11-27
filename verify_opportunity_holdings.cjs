const {chromium}=require('C:/Users/Administrator/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
const fs=require('fs');
(async()=>{
 const browser=await chromium.launch({channel:'msedge',headless:true});
 const page=await browser.newPage({viewport:{width:1920,height:1080}});
 await page.setContent(fs.readFileSync('page_check_triple_holdings.html','utf8'));
 await page.locator('.opportunity-grid').evaluate((e,html)=>{const d=document.createElement('div');d.innerHTML=html;e.closest('.card').replaceWith(d)},fs.readFileSync('reports/opportunity-holdings-fragment.html','utf8'));
 for(const populated of [false,true]){
  if(populated)await page.locator('#opportunity-holdings').evaluate((e,html)=>{e.outerHTML=html},fs.readFileSync('reports/opportunity-holdings-sample.html','utf8'));
  for(const width of [1920,1440,1024,700,375]){
   await page.setViewportSize({width,height:1080});
   const metrics=await page.locator('#opportunity-holdings').evaluate(e=>({w:e.clientWidth,scroll:e.scrollWidth}));
   if(metrics.scroll>metrics.w+1)throw Error('Panel overflow '+JSON.stringify(metrics));
   console.log('Layout',populated,width,metrics);
  }
 }
 await page.setViewportSize({width:1920,height:1080});
 const positions=await page.locator('.opportunity-grid>section').evaluateAll(es=>es.map(e=>({id:e.id,x:e.getBoundingClientRect().x,y:e.getBoundingClientRect().y})));
 console.log('Columns',positions);
 if(positions[2].x<=positions[1].x)throw Error('Not in third column');
 await page.locator('.opportunity-grid').screenshot({path:'reports/opportunity-holdings-layout.png'});
 await page.locator('.opportunity-grid .tv-add button').first().click();
 console.log('Buy dialog',await page.locator('dialog[open]').count());
 await browser.close();
})().catch(e=>{console.error(e);process.exit(1)});

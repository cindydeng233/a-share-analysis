const {chromium}=require('C:/Users/Administrator/.cache/codex-runtimes/codex-primary-runtime/dependencies/node/node_modules/playwright');
(async()=>{
 const browser=await chromium.launch({channel:'msedge',headless:true});
 const page=await browser.newPage({viewport:{width:1440,height:1000}});
 await page.goto('http://127.0.0.1:8877/#triple-holdings',{waitUntil:'domcontentloaded',timeout:120000});
 await page.locator('#triple-holdings').screenshot({path:'reports/triple-holdings-live.png'});
 console.log('Live section:',await page.locator('#triple-holdings').innerText());
 console.log('Recording forms:',await page.locator('form[action="/api/triple-holdings/add"]').count());
 for(const width of [1440,1024,700,375]){
  await page.setViewportSize({width,height:1000});
  console.log('Layout',width,await page.locator('#triple-holdings').evaluate(e=>({width:e.clientWidth,scroll:e.scrollWidth,ok:e.scrollWidth<=e.clientWidth+1})));
 }
 await browser.close();
})().catch(e=>{console.error(e);process.exit(1)});

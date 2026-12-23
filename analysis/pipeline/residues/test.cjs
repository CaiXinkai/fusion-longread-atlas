const {chromium}=require('playwright'),assert=require('node:assert/strict')
;(async()=>{
const b=await chromium.launch({channel:'chrome'}),base='http://127.0.0.1:18000/'
try{
 const p=await b.newPage()
 await p.goto(base+'residues.html')
 await p.waitForSelector('tbody tr')
 assert.match(await p.locator('#count').innerText(),/^190 /)
 await p.fill('#query','L1196M')
 assert.equal(await p.locator('tbody tr').count(),6)
 await p.fill('#query','')
 await p.check('#low')
 assert.equal(await p.locator('tbody tr').count(),1)
 const records=await p.evaluate(async()=> (await (await fetch('data/residues-v1.json')).json()).records)
 const jobs=Object.entries(records)
 await Promise.all(Array.from({length:3},async()=>{
 const page=await b.newPage()
 page.setDefaultTimeout(8500)
 while(jobs.length){
 const [key,o]=jobs.pop(),r=o.items[0]
 await page.goto(base+'fusion.html?'+new URLSearchParams({id:o.pair,residue:key,site:r.id})+'#proteinPanel')
 try{
 await page.waitForSelector('.rs-letter.active')
 assert.equal(await page.locator('.rs-alt').count(),o.sha?0:1)
 if(o.sha)assert.equal(await page.locator('#proteinText').textContent(),o.pep)
 await page.locator('.rs-letter.active').first().click()
 assert.ok((await page.locator('.rs-dialog').innerText()).includes(o.sample))
 await page.keyboard.press('Escape')
 if(o.sha&&await page.locator('[data-domain]').count())await page.locator('[data-domain]').first().click()
 await page.locator('.rs-tags button').first().click()
 assert.ok(await page.locator('.rs-dialog a').count())
 }catch(e){console.error(o.pair,key,e.message.slice(0,160));process.exitCode=1}
 }
 }))
 console.log('Checked',Object.keys(records).length)
}finally{await b.close()}
})()

// 复现：版本面板关闭后焦点是否回到入口；搜索面板关闭后页面能否继续点击。只读。
import {open,BASE,out} from './common.mjs';
const {browser,page}=await open('prp_member_a',{width:1366,height:900});
const info=async (tag)=>console.log(tag, JSON.stringify(await page.evaluate(()=>({
  active:(document.activeElement?.textContent||document.activeElement?.tagName||'').trim().slice(0,30),
  bodyPE:getComputedStyle(document.body).pointerEvents, htmlPE:getComputedStyle(document.documentElement).pointerEvents,
  dialogs:document.querySelectorAll('[role=dialog]').length,
  openDialogs:Array.from(document.querySelectorAll('[role=dialog]')).filter(d=>d.getAttribute('data-state')!=='closed').length}))));
try{
 await page.goto(BASE+'/patient-records/89114c3d-dfdc-44f8-85e1-cf91d5a6c576?page=28'); await page.waitForTimeout(5000);
 const version=page.getByRole('button',{name:/上传版本/}).first();
 console.log('version trigger:', await version.innerText());
 await version.focus(); await page.keyboard.press('Enter'); await page.waitForTimeout(800); await info('version open');
 await page.keyboard.press('Escape'); await page.waitForTimeout(500); await info('version after Esc');
 await version.click(); await page.waitForTimeout(800);
 const close=page.getByRole('button',{name:/关闭/}).last(); await close.click(); await page.waitForTimeout(500); await info('version after 关闭 button');
 await page.locator('#record-search').fill('体温');
 await page.getByRole('button',{name:'查找',exact:true}).click(); await page.waitForTimeout(3000); await info('search open');
 await page.keyboard.press('Escape'); await page.waitForTimeout(500); await info('search after Esc');
 await page.getByRole('button',{name:'转录',exact:true}).click({timeout:5000}).then(()=>console.log('click 转录 ok')).catch(e=>console.log('click 转录 FAIL',e.message.split('\n')[0]));
 await page.waitForTimeout(1500);
 const t=page.getByRole('button',{name:'查看表格',exact:true}).first();
 console.log('table buttons:', await page.getByRole('button',{name:'查看表格',exact:true}).count());
 await t.click({timeout:5000}).then(()=>console.log('click 查看表格 ok')).catch(e=>console.log('click 查看表格 FAIL',e.message.split('\n').slice(0,6).join(' | ')));
 await page.screenshot({path:out+'probe-after-search.png'});
}finally{await browser.close();}

// 复现：版本面板 → 合并对话框 → 键盘搜索，依次按 Esc 关闭后，页面状态与"转录"按钮可点性。只读。
import {open,BASE,out} from './common.mjs';
const {browser,page}=await open('prp_member_a',{width:1366,height:900});
const st=async(tag)=>console.log(tag,JSON.stringify(await page.evaluate(()=>({bodyPE:getComputedStyle(document.body).pointerEvents,
  open:Array.from(document.querySelectorAll('[role=dialog],[data-state=open]')).map(e=>e.getAttribute('role')+':'+(e.getAttribute('aria-label')||e.textContent.trim().slice(0,20))).slice(0,5)}))));
try{
 await page.goto(BASE+'/patient-records/89114c3d-dfdc-44f8-85e1-cf91d5a6c576?page=28'); await page.waitForTimeout(5000);
 const version=page.getByRole('button',{name:/上传版本/}).first(); await version.focus(); await page.keyboard.press('Enter'); await page.waitForTimeout(800);
 await page.keyboard.press('Escape'); await page.waitForTimeout(500); await st('after version');
 const menu=page.getByRole('button',{name:'操作',exact:true}); await menu.click(); await page.getByRole('menuitem',{name:/合并/}).click(); await page.getByRole('dialog').last().waitFor(); await page.waitForTimeout(800);
 await page.keyboard.press('Escape'); await page.waitForTimeout(500); await st('after merge');
 await page.locator('#record-search').fill('体温'); const search=page.getByRole('button',{name:'查找',exact:true}); await search.focus(); await page.keyboard.press('Enter'); await page.waitForTimeout(3000);
 await page.keyboard.press('Escape'); await page.waitForTimeout(1200); await st('after search');
 await page.screenshot({path:out+'probe-sequence.png'});
 await page.getByRole('button',{name:'转录',exact:true}).click({timeout:5000}).then(()=>console.log('转录 ok')).catch(e=>console.log('转录 FAIL',e.message.split('\n').filter(l=>/intercept|stable|visible/.test(l)).slice(0,3).join(' | ')));
}finally{await browser.close();}

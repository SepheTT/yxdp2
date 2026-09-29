// 复现：从"操作"菜单打开对话框，用 Esc 或"取消"关闭后，页面是否仍可点击（body pointer-events）。只读，不提交。
import {open,BASE} from './common.mjs';
const {browser,page}=await open('prp_member_a',{width:1366,height:900});
const pe=()=>page.evaluate(()=>getComputedStyle(document.body).pointerEvents);
try{
 for (const [item, how] of [[/合并/,'Escape'],[/合并/,'取消'],[/作废/,'Escape'],[/作废/,'取消']]) {
  await page.goto(BASE+'/patient-records/89114c3d-dfdc-44f8-85e1-cf91d5a6c576?page=28'); await page.waitForTimeout(4000);
  await page.getByRole('button',{name:'操作',exact:true}).click(); await page.getByRole('menuitem',{name:item}).first().click();
  const dlg=page.getByRole('dialog').last(); await dlg.waitFor(); await page.waitForTimeout(600);
  if (how==='Escape') await page.keyboard.press('Escape'); else await dlg.getByRole('button',{name:'取消'}).first().click();
  await page.waitForTimeout(800);
  console.log(String(item), how, 'body pointer-events =', await pe());
 }
}finally{await browser.close();}

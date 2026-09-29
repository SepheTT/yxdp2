// 复现：版本面板打开时焦点位置、关闭后是否回到"上传版本"按钮。只读。
import {open,BASE} from './common.mjs';
const {browser,page}=await open('prp_member_a',{width:1366,height:900});
const active=()=>page.evaluate(()=>{const e=document.activeElement;return `${e?.tagName}:${(e?.getAttribute('data-slot')||'')}:${(e?.innerText||'').trim().slice(0,20)}`;});
try{
 await page.goto(BASE+'/patient-records/89114c3d-dfdc-44f8-85e1-cf91d5a6c576?page=28'); await page.waitForTimeout(5000);
 const v=page.getByRole('button',{name:/上传版本/}).first();
 for (const how of ['Escape','关闭']) {
  await v.focus(); await page.keyboard.press('Enter'); await page.waitForTimeout(900); console.log(how,'open ->',await active());
  if (how==='Escape') await page.keyboard.press('Escape'); else await page.getByRole('dialog').getByRole('button',{name:/关闭|Close/}).last().click();
  await page.waitForTimeout(700);
  console.log(how,'closed ->',await active(),'| returned:',await v.evaluate(e=>document.activeElement===e));
 }
}finally{await browser.close();}

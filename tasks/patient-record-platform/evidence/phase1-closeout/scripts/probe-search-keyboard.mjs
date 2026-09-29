// 复现：键盘触发搜索并按 Esc 关闭后，"转录"按钮是否可点击。只读。
import {open,BASE,out} from './common.mjs';
const {browser,page}=await open('prp_member_a',{width:1366,height:900});
try{
 await page.goto(BASE+'/patient-records/89114c3d-dfdc-44f8-85e1-cf91d5a6c576?page=28'); await page.waitForTimeout(5000);
 await page.getByRole('button',{name:'分类信息',exact:true}).click(); await page.waitForTimeout(1500);
 await page.locator('#record-search').fill('体温');
 const search=page.getByRole('button',{name:'查找',exact:true}); await search.focus(); await page.keyboard.press('Enter'); await page.waitForTimeout(3000);
 await page.keyboard.press('Escape'); await page.waitForTimeout(800);
 const b=page.getByRole('button',{name:'转录',exact:true});
 console.log('转录 count', await b.count(), 'visible', await b.first().isVisible(), 'enabled', await b.first().isEnabled());
 console.log('box', JSON.stringify(await b.first().boundingBox()));
 await page.screenshot({path:out+'probe-search-keyboard.png'});
 const t=await page.locator('main').innerText(); console.log(t.slice(0,600));
}finally{await browser.close();}

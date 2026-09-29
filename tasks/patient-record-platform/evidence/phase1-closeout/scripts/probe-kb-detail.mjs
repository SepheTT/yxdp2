// 排查：知识库文件详情中"查看解析内容"按钮的状态。只读。
import {open,BASE,out} from './common.mjs';
const {browser,page}=await open('prp_admin',{width:1440,height:900});
try{
 await page.goto(BASE+'/library'); await page.getByRole('tab',{name:'系统知识库',exact:true}).click(); await page.waitForTimeout(2500);
 await page.getByText('closeout-kb-fixture.pdf',{exact:true}).first().click(); await page.waitForTimeout(2500);
 const b=page.getByTestId('document-parsed-content-action');
 console.log('count',await b.count(),'visible',await b.first().isVisible().catch(()=>null),'enabled',await b.first().isEnabled().catch(()=>null));
 await b.first().click(); await page.waitForTimeout(4000);
 const d=page.getByTestId('document-parsed-content-drawer'); console.log('drawer',await d.count()); console.log((await d.first().innerText().catch(()=>'')).slice(0,900));
 await page.screenshot({path:out+'probe-kb-detail.png'});
}finally{await browser.close();}

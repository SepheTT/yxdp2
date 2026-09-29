// 用法：node search-failure.mjs。仅拦截当前浏览器搜索响应，模拟HTTP503；不改服务或数据库。
// 预期显示“搜索失败”，不是零结果；取消拦截后可重新查询，原件仍可读。
import {open,BASE,fixture,out,check} from './common.mjs';
const f=fixture(),s=f.samples.find(s=>s.encounter_id&&s.status==='active'&&s.uploaded_by===f.users.prp_member_a);check(s,'缺样例');
const {browser,page}=await open('prp_member_a');
try{
 await page.goto(BASE+`/patient-records/${s.encounter_id}?version=${s.version_id}`);
 await page.route('**/patient-records/versions/*/search?*',r=>r.fulfill({status:503,contentType:'application/json',body:JSON.stringify({detail:'CLOSEOUT_INJECTED_SEARCH_FAILURE'})}));
 await page.locator('#record-search').fill('体温');await page.getByRole('button',{name:'查找',exact:true}).click();
 await page.getByText(/搜索失败/).waitFor();check(!await page.getByText('没有找到匹配文字',{exact:true}).isVisible(),'失败被伪装为空');
 await page.screenshot({path:out+'search-failure.png'});await page.keyboard.press('Escape');await page.unroute('**/patient-records/versions/*/search?*');
 await page.getByRole('button',{name:'查找',exact:true}).click();await page.getByText(/找到 \d+ 处/).waitFor();
 await page.screenshot({path:out+'search-recovered.png'});
}finally{await browser.close();}

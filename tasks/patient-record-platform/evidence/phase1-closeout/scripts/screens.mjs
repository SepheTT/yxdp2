// 用法：node screens.mjs。先运行 db-audit/content-audit；只打开已有页面和对话框，不提交写入。
// 预期四种宽度全部截图、页面无横向滚动、搜索/版本/合并关闭后焦点回到入口；缺夹具直接失败。
import {open,BASE,fixture,out,save,check} from './common.mjs';
const f=fixture(),a=f.users.prp_member_a;
const sample=f.samples.find(s=>s.sample==='s1'&&s.status==='active'&&s.uploaded_by===a&&s.encounter_id&&f.encounters.find(e=>e.encounter_id===s.encounter_id)?.root===s.encounter_id);
const pending=f.versions.find(v=>v.uploaded_by===a&&!v.encounter_id&&v.status==='active');
check(sample&&pending,'需A的有效样例1和待确认上传，脚本不会创建');
const result=[];
for(const width of [1366,1440,1920,390]){
 const {browser,page}=await open('prp_member_a',{width,height:900});
 try{
  async function shot(name){await page.waitForTimeout(500);await page.screenshot({path:out+`${width}-${name}.png`,fullPage:true});const dimensions=await page.evaluate(()=>({scroll:document.documentElement.scrollWidth,client:document.documentElement.clientWidth}));result.push({width,name,...dimensions,ok:dimensions.scroll<=dimensions.client+1});}
  // 焦点留在弹层内直接按 Esc（先 Tab 会把焦点移出非模态的搜索面板，使 Esc 不再作用于面板）。
  async function closeAndFocus(trigger,name){await page.keyboard.press('Escape');await page.waitForTimeout(300);const focused=await trigger.evaluate(e=>document.activeElement===e);result.push({width,name,focusReturned:focused,ok:focused});}
  await page.goto(BASE+'/patient-records');await page.getByRole('button',{name:/上传病历/}).first().waitFor();await shot('列表');
  await page.getByRole('button',{name:/上传病历/}).first().click();await shot('上传');await page.keyboard.press('Escape');
  await page.goto(BASE+`/patient-records/uploads/${pending.version_id}`);await page.getByText('确认是哪次就诊',{exact:false}).first().waitFor();await shot('确认身份');
  await page.goto(BASE+`/patient-records/${sample.encounter_id}?page=28`);
  for(const label of ['原件','转录','对照','分类信息']){await page.getByRole('button',{name:label,exact:true}).click();await shot(label);}
  const version=page.getByRole('button',{name:/上传版本/}).first();await version.focus();await page.keyboard.press('Enter');await shot('版本面板');await closeAndFocus(version,'版本焦点');
  const menu=page.getByRole('button',{name:'操作',exact:true});await menu.click();await page.getByRole('menuitem',{name:/合并/}).click();await page.getByRole('dialog').last().waitFor();await shot('合并对话框');await closeAndFocus(menu,'合并焦点');
  await page.locator('#record-search').fill('体温');
  const search=page.getByRole('button',{name:'查找',exact:true});await search.focus();await page.keyboard.press('Enter');await shot('搜索');await closeAndFocus(search,'搜索焦点');
  await page.waitForTimeout(1200); // 等搜索面板收起动画结束
  await page.getByRole('button',{name:'转录',exact:true}).click();
  const table=page.getByRole('button',{name:'查看表格',exact:true}).first();await table.click();await shot('表格');
  const scrollers=await page.evaluate(()=>Array.from(document.querySelectorAll('*')).filter(e=>e.scrollWidth>e.clientWidth+1&&['auto','scroll'].includes(getComputedStyle(e).overflowX)).map(e=>{e.scrollLeft=100;return {moved:e.scrollLeft>0};}));
  result.push({width,name:'表格局部横向滚动',scrollers,ok:scrollers.some(s=>s.moved)||width>=1440});await page.keyboard.press('Escape');
 }finally{await browser.close();save('screens.json',result);}
}
check(result.every(r=>r.ok),'屏幕或焦点检查失败；见screens.json与截图，需Claude人工确认文字遮挡和状态');

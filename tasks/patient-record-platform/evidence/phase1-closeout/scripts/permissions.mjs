// 用法：node permissions.mjs（先运行 db-audit.py）。预期所有账号×入口断言通过。
// 只发送应被拒绝的写请求；上传人/管理员可成功的写请求记“不执行”。422不算权限拒绝。
import {open,BASE,api,data,check,fixture,save} from './common.mjs';
const f=fixture(),report=[];let failures=0;
const owner=f.users.prp_member_a;
check(owner && Object.keys(f.users).length===5,'缺五账号夹具');
const versions=f.versions.filter(v=>v.uploaded_by===owner);
check(versions.some(v=>v.status==='voided'),'缺A的作废版本夹具');
check(versions.some(v=>!v.encounter_id),'缺A的待确认上传夹具');
check(f.merges.length,'缺已合并旧链接夹具');
const canRead=u=>u==='prp_member_a'||u==='prp_admin';
for(const user of Object.keys(f.users)){
 const {browser,page}=await open(user);
 try{
 await page.goto(BASE+'/patient-records');
 async function run(name,path,expected,method='GET',body){
  const r=await api(page,path,method,body);const ok=r.status===expected;
  report.push({user,name,path,method,expected,actual:r.status,ok});if(!ok)failures++;
  if(method==='POST'&&r.status>=200&&r.status<300){save('permissions.json',report);throw Error('应拒绝的写操作成功，立即停止，不自动回滚');}
  return r;
 }
 for(const kind of ['versions','encounters'])for(const status of ['active','voided']){
  const path=`/${kind}?status=${status}&limit=200`;
  const r=await run('列表与计数',path,user==='prp_chatfirst'?403:200);
  if(r.status!==200)continue;
  let expected;
  if(kind==='versions')expected=f.versions.filter(v=>v.status===status);
  else expected=f.encounters.filter(e=>e.root===e.encounter_id).filter(e=>{
   const ids=f.encounters.filter(x=>x.root===e.encounter_id).map(x=>x.encounter_id);
   const active=f.versions.some(v=>ids.includes(v.encounter_id)&&v.status==='active');
   return status==='active'?active:!active;
  });
  if(user!=='prp_admin')expected=expected.filter(x=>x.uploaded_by===f.users[user]);
  const all=[...data(r).items];for(let offset=200;offset<data(r).total;offset+=200)all.push(...data(await api(page,path+`&offset=${offset}`)).items);
  const key=kind==='versions'?'version_id':'encounter_id';
  const ok=data(r).total===expected.length&&JSON.stringify(all.map(x=>x[key]).sort())===JSON.stringify(expected.map(x=>x[key]).sort());
  report.push({user,name:'全量列表ID及总数',kind,status,ok});if(!ok)failures++;
  await run('上传人过滤',path+`&uploaded_by=${owner}`,user==='prp_admin'||user==='prp_member_a'?200:403);
 }
 // 有权账号先发现真实表格与目录ID；没有真实夹具不能以无效ID的404冒充鉴权。
 for(const v of versions){
  const b=`/versions/${v.version_id}`,allowed=canRead(user),denied=user==='prp_chatfirst'?403:404;
  for(const suffix of ['', '/original','/identity-candidates'])await run('版本/原件/身份读取',b+suffix,allowed?200:denied);
  const sample=f.samples.find(s=>s.version_id===v.version_id);
  if(sample){
   for(const suffix of ['/pages?limit=500','/progress','/pages/1/content','/pages/1.png','/facts/summary','/facts?page_size=200','/search?q=体温','/documents'])await run('内容读取',b+suffix,allowed?200:denied);
   const targets=f.contentTargets?.[v.version_id];
   check(targets?.table && targets?.document,'先运行 content-audit.mjs 建立真实表格和文书夹具');
   for(const suffix of [`/pages/${targets.table.page}/content`,`/pages/${targets.table.page}/crop.png?unit_id=${encodeURIComponent(targets.table.id)}`,`/documents/${targets.document}`])await run('表格/裁剪/文书',b+suffix,allowed?200:denied);
  }
  for(const action of ['void','restore','identity-confirmation']){
   if(allowed){report.push({user,name:action,path:b+'/'+action,result:'不执行：属于可能成功的写操作'});continue;}
   const body=action==='identity-confirmation'?{revision:v.revision,action:'new',values:[{field:'medical_record_no',value:'closeout-denied'}],modification_basis:'权限拒绝验证'}:{revision:v.revision};
   await run(action,b+'/'+action,user==='prp_member_b'?404:403,'POST',body);
  }
 }
 for(const e of f.encounters.filter(e=>e.uploaded_by===owner)){
  const b=`/encounters/${e.encounter_id}`,allowed=canRead(user),denied=user==='prp_chatfirst'?403:404;
  const v=versions.find(v=>v.encounter_id===e.encounter_id);check(v,'就诊无版本');
  for(const suffix of ['', '/versions',`/read-version?version_id=${v.version_id}`,'/merge-candidates']){
   const r=await run('详情/历史/合并旧链接/候选',b+suffix,allowed?(suffix==='/merge-candidates'&&e.root!==e.encounter_id?409:200):denied);
   if(r.status===200&&suffix==='/merge-candidates')for(const candidate of [...data(r).items,...data(r).hints]){
    const ce=f.encounters.find(x=>x.encounter_id===candidate.encounter_id);
    const ids=f.encounters.filter(x=>x.root===candidate.encounter_id).map(x=>x.encounter_id);
    const ok=ce?.uploaded_by===owner&&f.versions.some(v=>ids.includes(v.encounter_id)&&v.status==='active');
    report.push({user,name:'候选同上传人且有效',id:candidate.encounter_id,ok});if(!ok)failures++;
   }
  }
  for(const action of ['void','merge']){
   if(allowed){report.push({user,name:action,result:'不执行：属于可能成功的写操作'});continue;}
   await run(action,b+'/'+action,user==='prp_member_b'?404:403,'POST',action==='void'?{revision:e.revision}:{source_revision:e.revision,target_revision:e.revision,target_encounter_id:e.encounter_id,reason:'权限拒绝验证'});
  }
 }
 // 管理员跨上传人合并应在事务前拒绝。
 if(user==='prp_admin'){
  const a=f.encounters.find(e=>e.uploaded_by===owner),b=f.encounters.find(e=>e.uploaded_by===f.users.prp_member_b);check(a&&b,'缺跨人夹具');
  await run('管理员跨人合并',`/encounters/${a.encounter_id}/merge`,409,'POST',{target_encounter_id:b.encounter_id,source_revision:a.revision,target_revision:b.revision,reason:'跨人拒绝验证'});
 }
 // 页面准入的文字证据，与API证据分开。
 await page.goto(BASE+`/patient-records/${f.encounters.find(e=>e.uploaded_by===owner).encounter_id}`);
 await page.waitForTimeout(1500);
 await page.screenshot({path:new URL(`../results/acl-${user}.png`,import.meta.url).pathname});
 }finally{await browser.close();save('permissions.json',report);}
}
check(!failures,`${failures} 项权限断言失败`);

// 用法：node history.mjs before|after。仅只读；before保存旧版固定链接和内容哈希。
// Claude完成已获授权的新上传/合并后运行after；预期所有旧页、事实、表格、搜索和原件哈希不变。
// 本脚本不执行上传/合并，也不能在没有中间操作时单凭两次相同快照宣布回放通过。
import fs from 'node:fs';import crypto from 'node:crypto';
import {open,BASE,fixture,api,data,out,save,check} from './common.mjs';
const mode=process.argv[2];check(['before','after'].includes(mode),'用法 before|after');
const f=fixture(),baseline=mode==='after'?JSON.parse(fs.readFileSync(out+'history-before.json','utf8')):null;
if(mode==='before')check(!fs.existsSync(out+'history-before.json'),'已有基线，禁止覆盖');
const {browser,page}=await open('prp_admin');const report=[];
try{
 await page.goto(BASE+'/patient-records');
 const targets=baseline?baseline.map(x=>x.target):f.samples.filter(s=>s.encounter_id);
 for(const target of targets){
  const b=`/versions/${target.version_id}`,parts={};
  const original=await api(page,b+'/original');check(original.status===200,'原件不可读');parts.original=original.hash;
  for(let n=1;n<=target.pages;n++){const p=data(await api(page,b+`/pages/${n}/content?view=all`));parts['page'+n]={transcript:p.transcript,units:p.units};}
  const directory=data(await api(page,b+'/documents'));parts.documents={items:directory.items,roles:directory.roles};
  parts.facts=[];for(let n=1;;n++){const r=data(await api(page,b+`/facts?page_size=200&page=${n}`));parts.facts.push(...r.items);if(n*200>=r.total)break;}
  parts.search=[];for(let n=1;;n++){const r=data(await api(page,b+`/search?q=体温&page=${n}`));parts.search.push(...r.items);if(n*r.page_size>=r.total)break;}
  const link=`/patient-records/${target.encounter_id}?version=${target.version_id}&page=1`;
  const resolved=data(await api(page,`/encounters/${target.encounter_id}/read-version?version_id=${target.version_id}`));check(resolved.version_id===target.version_id,'旧链接换版');
  const hashes=Object.fromEntries(Object.entries(parts).map(([k,v])=>[k,crypto.createHash('sha256').update(JSON.stringify(v)).digest('hex')]));
  report.push({target,link,hashes});
  await page.goto(BASE+link);await page.getByRole('button',{name:'对照',exact:true}).waitFor();await page.screenshot({path:out+`history-${mode}-${target.version_id}.png`});
 }
 save(`history-${mode}.json`,report);
 if(baseline)check(JSON.stringify(baseline.map(x=>x.hashes))===JSON.stringify(report.map(x=>x.hashes)),'旧版内容发生变化，见两个快照');
}finally{await browser.close();}

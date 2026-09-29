// 用法：node content-audit.mjs。只读；逐版本遍历三样例的页面、表格、事实、搜索、原件。
// 预期哈希一致、页号完整、文书主归属无重叠、来源页可开。不能证明OCR准确率或人工质量。
import fs from 'node:fs';import crypto from 'node:crypto';
import {open,BASE,SAMPLES,api,data,check,fixture,save,out} from './common.mjs';
const f=fixture(),results=[];f.contentTargets={};
const {browser,page}=await open('prp_admin');
try{
 await page.goto(BASE+'/patient-records');
 for(const label of ['s1','s2','s3'])check(f.samples.some(s=>s.sample===label),'缺样例 '+label);
 for(const s of f.samples){
  const b=`/versions/${s.version_id}`,local=crypto.createHash('sha256').update(fs.readFileSync(SAMPLES[s.sample])).digest('hex');
  const original=await api(page,b+'/original');check(original.status===200&&original.hash===local&&local===s.file_sha256,'原件哈希不符');
  const ps=data(await api(page,b+'/pages?limit=500'));check(ps.total===s.pages&&ps.items.length===s.pages,'页面数不符');
  check(JSON.stringify(ps.items.map(x=>x.page_no).sort((a,b)=>a-b))===JSON.stringify(Array.from({length:s.pages},(_,i)=>i+1)),'页号不完整');
  const directory=data(await api(page,b+'/documents'));check(directory.items.length>0,'缺文书');check(directory.coverage?.monotonic===true&&directory.coverage?.uncovered===0&&directory.coverage?.overlaps===0,'目录覆盖或顺序异常');
  const rawIDs=new Set();const seen=new Set();for(const doc of directory.items)for(const uid of doc.unit_ids){check(!seen.has(uid),'文书覆盖重复 '+uid);seen.add(uid);}
  f.contentTargets[s.version_id]={document:directory.items[0].document_id};
  for(let n=1;n<=s.pages;n++){
   const p=data(await api(page,b+`/pages/${n}/content?view=all`));for(const u of p.units||[])rawIDs.add(u.unit_id);check(p.version_id===s.version_id,'页面串版');
   const png=await api(page,b+`/pages/${n}.png`);check(png.status===200&&png.bytes>100,'页图失败');
   const read=data(await api(page,b+`/pages/${n}/content`));
   for(const u of read.units||[])if(u.unit_type==='table'&&u.coordinates?.can_highlight&&!f.contentTargets[s.version_id].table){
    const crop=await api(page,b+`/pages/${n}/crop.png?unit_id=${encodeURIComponent(u.unit_id)}`);check(crop.status===200&&crop.bytes>100,'裁剪失败');f.contentTargets[s.version_id].table={page:n,id:u.unit_id};
   }
   // 在真实页面UI逐页加载，避免只证明API返回了图片。
   if(s.encounter_id){
    await page.goto(BASE+`/patient-records/${s.encounter_id}?version=${s.version_id}&page=${n}`);
    await page.getByRole('button',{name:'原件',exact:true}).click();
    // 页图经鉴权取回后以 blob: 地址显示，按替代文字定位本页原件图。
    await page.waitForFunction((n)=>Array.from(document.images).some(i=>i.alt===`病历原件第 ${n} 页`&&i.complete&&i.naturalWidth>0),n,{timeout:30000});
    await page.screenshot({path:out+`${s.sample}-${s.version_id}-p${n}.png`});
   }
  }
  const roles=Object.keys(directory.roles||{});check(roles.every(id=>!seen.has(id)),'文书与辅助角色重叠');
  check(JSON.stringify([...new Set([...seen,...roles])].sort())===JSON.stringify([...rawIDs].sort()),'文书覆盖缺失或额外单元');
  for(let pn=1;;pn++){
   const facts=data(await api(page,b+`/facts?page_size=200&page=${pn}`));
   for(const fact of facts.items||[]){check(fact.sources?.length,'事实无出处');for(const source of fact.sources){
    check(source.page_no>=1&&source.page_no<=s.pages,'事实来源页越界');
    const target=data(await api(page,b+`/pages/${source.page_no}/content?view=all`));
    check((target.units||[]).some(u=>u.unit_id===source.unit_id),'事实来源单元缺失');
   }}
   if(pn*200>=facts.total)break;check(pn<1000,'事实分页未收敛');
  }
  let hits=0;for(let pn=1;;pn++){
   const r=data(await api(page,b+`/search?q=体温&page=${pn}`));check(r.version_id===s.version_id,'搜索串版');
   for(const hit of r.items){const src=hit.source||hit;const n=src.page_no||hit.page_no;check(n>=1&&n<=s.pages,'搜索来源页');const p=data(await api(page,b+`/pages/${n}/content?view=all`));for(const u of p.units||[])rawIDs.add(u.unit_id);check(p.units.some(u=>u.unit_id===hit.unit_id),'搜索出处缺失');hits++;}
   if(pn*r.page_size>=r.total)break;
  }
  console.log('done',s.sample,s.version_id);results.push({sample:s.sample,version:s.version_id,pages:s.pages,originalHash:local,searchHits:hits,status:'API与逐页渲染完成；内容正确性待人工核对'});
 }
 save('inventory.json',f);save('content-audit.json',results);
}finally{await browser.close();}

// 用法：node export-review-pack.mjs —— 为内容人工核对导出冻结 108 页的系统结果（只读）。
// 输出到仓库外 ~/.yxdp2/prp-closeout-review/<sample>/：pNNN.content.json（转录单元）、documents.json（文书目录）。
// 原页图片由 render-pages.py 从原件渲染。版本与 M4 评估所用版本一致。
import fs from 'node:fs'; import os from 'node:os';
import {open,BASE,api,data} from './common.mjs';
const OUT=os.homedir()+'/.yxdp2/prp-closeout-review/';
const V={s1:'4f2d10ca-71a4-4c76-90a3-e3aae6fd8823',s2:'fa25d58b-b212-4fa5-bd70-055359418865',s3:'668c8462-31ab-481b-8038-4d56790549b5'};
const scope={s1:[...Array(49)].map((_,i)=>i+1),s2:[...Array(17)].map((_,i)=>i+1),
 s3:[...new Set([...Array(22)].map((_,i)=>i+25).concat([1,10,14,16,18,24,53,55,60,62,63,67,69,74,82,85,86,91,108,110]))].sort((a,b)=>a-b)};
const {browser,page}=await open('prp_admin');
try{
 await page.goto(BASE+'/patient-records');
 for(const [s,v] of Object.entries(V)){
  fs.mkdirSync(OUT+s,{recursive:true});
  fs.writeFileSync(OUT+s+'/documents.json',JSON.stringify(data(await api(page,`/versions/${v}/documents`)),null,1));
  for(const n of scope[s]) fs.writeFileSync(OUT+s+`/p${String(n).padStart(3,'0')}.content.json`,JSON.stringify(data(await api(page,`/versions/${v}/pages/${n}/content?view=all`)),null,1));
  console.log(s,scope[s].length,'pages');
 }
}finally{await browser.close();}

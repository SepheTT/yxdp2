// 用法：node kb-smoke.mjs /absolute/sanitized.pdf UNIQUE_KB_MARKER PATIENT_ONLY_TERM
// Claude执行：会通过UI上传一份无患者信息的测试PDF；不删除/重置/重新解析任何现有文件。
// PDF应含正文、表格及独有检索词。预期上传、原件预览、解析查看、真实检索非空；负查询不得返回病历来源。
import path from 'node:path';import {open,BASE,fixture,out,check,save} from './common.mjs';
const [file,marker,negative]=process.argv.slice(2);check(file&&marker&&negative,'必须提供PDF、正查询词、病历独有词');
const f=fixture(),name=path.basename(file),patientIDs=f.versions.flatMap(v=>[v.document_id,v.version_id]);
const {browser,page}=await open('prp_admin');const results=[];
try{
 async function request(url,body){return page.evaluate(async({url,body})=>{const t=localStorage.getItem('auth_token');const r=await fetch('/api/v1'+url,{method:body?'POST':'GET',headers:{'Content-Type':'application/json',Authorization:`Bearer ${t}`},body:body?JSON.stringify(body):undefined});return {status:r.status,body:await r.json()};},{url,body});}
 await page.goto(BASE+'/library');await page.getByRole('tab',{name:'系统知识库',exact:true}).click();
 await page.getByTestId('library-upload-action').click();await page.locator('input[type=file]:not([webkitdirectory])').setInputFiles(file);
 await page.getByText('已上传', {exact:false}).first().waitFor({timeout:60000});await page.screenshot({path:out+'kb-upload.png'});
 await page.keyboard.press('Escape');
 let doc;
 for(let i=0;i<120;i++){
  const r=await request('/kb/documents');check(r.status===200,'KB列表失败');const payload=r.body.data;const items=Array.isArray(payload)?payload:payload.items;check(Array.isArray(items),'KB列表契约变化');
  doc=items.find(x=>x.doc_title===name||x.title===name||x.original_name===name);
  if(doc){const probe=await request(`/kb/documents/${doc.doc_id}/retrieval-diagnostics/preview`,{query:marker,display_limit:12});if(probe.status===200&&probe.body.data.total_candidates>0){results.push({positive:probe.body.data});break;}}
  await page.waitForTimeout(5000);
 }
 check(doc&&results.length,'10分钟内未完成可检索处理，不能把空检索算通过');
 await page.reload();await page.getByRole('tab',{name:'系统知识库',exact:true}).click();await page.getByText(name,{exact:true}).first().click();
 await page.getByRole('button',{name:'预览',exact:true}).click();await page.screenshot({path:out+'kb-original.png'});await page.keyboard.press('Escape');
 // Esc 关闭预览时可能连同文件详情一起关闭，重新打开该文件再查看解析内容。
 if(!await page.getByTestId('document-parsed-content-action').isVisible().catch(()=>false)){await page.getByText(name,{exact:true}).first().click();}
 await page.getByTestId('document-parsed-content-action').click();
 // 抽屉默认是"文档结构"视图，正文在"原文内容"视图。
 await page.getByTestId('document-parsed-content-drawer').getByText('原文内容',{exact:true}).first().click();await page.getByText(marker,{exact:false}).first().waitFor();await page.screenshot({path:out+'kb-parsed.png'});await page.keyboard.press('Escape');
 const all=await request('/kb/documents');const payload=all.body.data;const docs=Array.isArray(payload)?payload:payload.items;
 let searched=0;
 for(const d of docs){
  check(!patientIDs.includes(d.doc_id),'病历进入知识库列表');
  const r=await request(`/kb/documents/${d.doc_id}/retrieval-diagnostics/preview`,{query:negative,display_limit:12});
  if(r.status!==200){results.push({doc:d.doc_id,status:r.status,result:'未核实：此知识库文档不可检索'});continue;}
  searched++;const serialized=JSON.stringify(r.body.data.candidates);
  check(!patientIDs.some(id=>serialized.includes(id)),'检索返回病历来源ID');
  check(!serialized.includes(negative),'病历独有词出现在知识库结果，需复核来源');
  results.push({doc:d.doc_id,status:r.status,candidateCount:r.body.data.total_candidates});
 }
 check(searched>0,'未执行有效负查询');save('kb-smoke.json',results);
 // 此处使用产品真实检索诊断API，覆盖全体可检索KB文档；不把它称作全局聊天问答验收。
 check(!results.some(r=>r.result),'存在未核实知识库文档，报告不得标全量通过');
}finally{await browser.close();}

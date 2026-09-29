// 共用模块：由同目录脚本导入；只输出断言摘要，不输出密码、令牌、病历正文。
import fs from 'node:fs';
export { open, BASE, SAMPLES } from '../../m1-browser/lib.mjs';
export const out = new URL('../results/', import.meta.url).pathname;
fs.mkdirSync(out, {recursive:true});
export const fixture = () => JSON.parse(fs.readFileSync(out+'inventory.json','utf8'));
export function save(name,data){fs.writeFileSync(out+name,JSON.stringify(data,null,2));}
export async function api(page,path,method='GET',body){
 return page.evaluate(async ({path,method,body})=>{
  const token=localStorage.getItem('auth_token');
  const r=await fetch('/api/v1/patient-records'+path,{method,credentials:'include',headers:{'Content-Type':'application/json',...(token?{Authorization:`Bearer ${token}`}:{})},body:body?JSON.stringify(body):undefined});
  if((r.headers.get('content-type')||'').includes('json')) return {status:r.status,data:await r.json()};
  const bytes=new Uint8Array(await r.arrayBuffer());
  const hash=Array.from(new Uint8Array(await crypto.subtle.digest('SHA-256',bytes))).map(x=>x.toString(16).padStart(2,'0')).join('');
  return {status:r.status,bytes:bytes.length,hash};
 },{path,method,body});
}
export const data=r=>{if(r.status!==200)throw Error(`HTTP ${r.status}`);return r.data.data;};
export function check(ok,message){if(!ok)throw Error(message);}

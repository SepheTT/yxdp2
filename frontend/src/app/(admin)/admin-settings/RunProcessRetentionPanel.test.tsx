import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<html><body></body></html>', {url:'http://localhost'});
for (const [key,value] of Object.entries({window:dom.window, document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,localStorage:dom.window.localStorage,React,IS_REACT_ACT_ENVIRONMENT:true})) Object.defineProperty(globalThis,key,{value,configurable:true,writable:true});
async function main() {
 const {render,fireEvent,waitFor,cleanup} = await import('@testing-library/react');
 const {RunProcessRetentionPanel} = await import('./RunProcessRetentionPanel');
 let saved = {enabled:false,days:90,exclude_run_ids:['preserved-run']};
 const calls: {url:string;method:string;body:any}[] = [];
 globalThis.fetch = async (input,init) => {
  const method=init?.method || 'GET', body=init?.body ? JSON.parse(String(init.body)) : null;
  calls.push({url:String(input),method,body}); if(method==='PUT') saved=body;
  return new Response(JSON.stringify({success:true,data:saved}),{status:200,headers:{'Content-Type':'application/json'}});
 };
 const view=render(<RunProcessRetentionPanel/>);
 await waitFor(()=>assert.ok(view.getByLabelText('启用每日清理')));
 assert.equal((view.getByLabelText('启用每日清理') as HTMLInputElement).checked,false);
 assert.equal((view.getByLabelText('过程明细保留天数') as HTMLInputElement).value,'90');
 fireEvent.click(view.getByLabelText('启用每日清理'));
 fireEvent.change(view.getByLabelText('过程明细保留天数'),{target:{value:'30'}});
 fireEvent.click(view.getByText('保存设置'));
 await waitFor(()=>assert.ok(view.getByText(/无需重启/)));
 assert.deepEqual(calls.at(-1)?.body,{enabled:true,days:30,exclude_run_ids:['preserved-run']});
 assert.equal(calls.filter(c=>c.method==='PUT').length,1);
 assert.ok(view.getByText(/原输入恢复和只补跑失败项/));
 cleanup(); console.log('PASS retention defaults, enable/save, exclusion preservation and expiry explanation');
}
main().catch(e=>{console.error(e);process.exitCode=1;});

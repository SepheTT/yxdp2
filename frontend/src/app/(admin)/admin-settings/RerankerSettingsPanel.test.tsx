import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<html><body></body></html>', {url:'http://localhost'});
for (const [key,value] of Object.entries({window:dom.window, document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,localStorage:dom.window.localStorage,React,IS_REACT_ACT_ENVIRONMENT:true})) Object.defineProperty(globalThis,key,{value,configurable:true,writable:true});
async function main() {
 const {render,fireEvent,waitFor,cleanup} = await import('@testing-library/react');
 const {RerankerSettingsPanel} = await import('./RerankerSettingsPanel');
 let saved = {backend:'local', api_base:'https://example.org/v1',model_name:'bge-reranker-v2-m3',timeout_seconds:15,version:1,enabled:true,local_model_name:'/models/bge',key_configured:true,source:'settings'};
 const calls: {url:string;method:string;body:any}[] = [];
 globalThis.fetch = async (input,init) => {
  const url=String(input), method=init?.method || 'GET', body=init?.body ? JSON.parse(String(init.body)) : null;
  calls.push({url,method,body});
  if(method==='PUT') saved={...saved,...body,version:saved.version+1};
  return new Response(JSON.stringify({success:true,data:url.endsWith('/test') ? {ok:true,elapsed_ms:20} : saved}),{status:200,headers:{'Content-Type':'application/json'}});
 };
 const view=render(<RerankerSettingsPanel/>);
 await waitFor(()=>assert.ok(view.getByText('本地模型（当前服务器）')));
 assert.equal(calls.length,1);
 fireEvent.click(view.getByLabelText('远程接口（公网或院内服务）'));
 assert.equal((view.getByText('测试已保存配置') as HTMLButtonElement).disabled,true);
 fireEvent.click(view.getByText('保存配置'));
 await waitFor(()=>assert.ok(view.getByText(/已保存，后续检索/)));
 assert.equal(calls[1].body.backend,'remote'); assert.equal(calls[1].body.api_key,undefined);
 assert.equal(calls.filter(c=>c.url.endsWith('/test')).length,0);
 fireEvent.click(view.getByText('测试已保存配置'));
 await waitFor(()=>assert.ok(view.getByText(/连接测试通过/)));
 fireEvent.click(view.getByLabelText('本地模型（当前服务器）'));
 fireEvent.click(view.getByText('保存配置'));
 await waitFor(()=>assert.equal(calls.at(-1)?.body.backend,'local'));
 await waitFor(()=>assert.ok(view.getByText(/已保存，后续检索/)));
 cleanup(); console.log('PASS local/remote switch, save-only, explicit probe, secret preservation');
}
main().catch(e=>{console.error(e);process.exitCode=1;});

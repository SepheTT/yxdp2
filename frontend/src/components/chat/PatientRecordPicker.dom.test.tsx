import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://127.0.0.1/'});
for(const key of ['window','self','document','navigator','HTMLElement','Element','Node','NodeFilter','Event','CustomEvent','MutationObserver','HTMLInputElement','localStorage','sessionStorage'])
  Object.defineProperty(globalThis,key,{value:(dom.window as unknown as Record<string,unknown>)[key]??dom.window,configurable:true});
Object.defineProperty(globalThis,'getComputedStyle',{value:dom.window.getComputedStyle.bind(dom.window),configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,requestAnimationFrame:(fn:()=>void)=>setTimeout(fn,0),cancelAnimationFrame:clearTimeout});
async function main(){
  const {render,screen,fireEvent,waitFor,cleanup}=await import('@testing-library/react');
  const {AppRouterContext}=await import('next/dist/shared/lib/app-router-context.shared-runtime');
  const {PatientRecordPicker}=await import('./PatientRecordPicker');
  const {PatientRecordChat}=await import('./PatientRecordChat');
  const paths:string[]=[];const posts:Array<{url:string;body:Record<string,unknown>}>=[];
  let cancel=0;
  const router={push:(path:string)=>paths.push(path),replace:()=>{},back:()=>{},forward:()=>{},refresh:()=>{},prefetch:async()=>{}};
  const binding={binding_id:'b',encounter_id:'e',version_id:'v1',revision:1,upload_sequence:1,status:'active',hospital:'济南市儿童医院',encounter_time:'2026-01-29',
    identifiers:[{identifier_type:'medical_record_no',raw_value:'1212419'},{identifier_type:'medical_record_no',raw_value:'1212419'},
      {identifier_type:'inpatient_no',raw_value:'1212419'},{identifier_type:'admission_count',raw_value:'2'},
      {identifier_type:'admission_date',raw_value:'2026-01-29'}],latest_version_id:'v2',latest_upload_sequence:2,latest_readable:true,latest_status:'active'};
  globalThis.fetch=(async(input:RequestInfo|URL,init?:RequestInit)=>{
    const url=String(input);const body=init?.body?JSON.parse(String(init.body)):{};
    if(init?.method&&init.method!=='GET')posts.push({url,body});
    let data:unknown;
    if(url.includes('/patient-records/encounters?'))data={success:true,data:{items:[{encounter_id:'e',identifier_summary:binding.identifiers,hospital:binding.hospital,source:null,encounter_time:binding.encounter_time,version_count:2,default_readable_version_id:'v1',
      visit_summary:{department:{value:'合成科室',detail_id:'summary'}}}],total:1}};
    else if(url.includes('/patient-records/encounters/e/versions'))data={success:true,data:{items:[{version_id:'v1',upload_sequence:1,status:'active',processing_status:'success',processing:{recognition:{status:'success'},classification:{run_ready:true}},created_at:'2026-01-29T10:00:00Z',
      visit_summary:{department:{value:'合成科室',detail_id:'summary'}},
    },{version_id:'v2',upload_sequence:2,status:'active',processing_status:'received',created_at:'2026-01-29T10:00:00Z',
      visit_summary:{diagnosis:{value:'合成历史摘要',detail_id:'second-summary',start:3,end:9}},
    }],total:2}};
    else if(url.endsWith('/chat/sessions'))data={session_id:'new',session_type:'patient_record'};
    else if(url.endsWith('/patient-record/messages'))data={items:[]};
    else if(url.endsWith('/messages')&&init?.method==='POST')return new Response(JSON.stringify({}),{status:500,headers:{'Content-Type':'application/json'}});
    else if(url.includes('/patient-record'))data=binding;
    else throw new Error('Unexpected request '+url);
    return new Response(JSON.stringify(data),{status:200,headers:{'Content-Type':'application/json'}});
  }) as typeof fetch;
  render(<AppRouterContext.Provider value={router}><PatientRecordPicker open onClose={()=>cancel++}/></AppRouterContext.Provider>);
  await waitFor(()=>assert.ok(screen.getByRole('button',{name:/病案号 1212419/})));
  assert.doesNotMatch(document.body.textContent || '', /济南市儿童医院/);
  const choice=screen.getByRole('button',{name:/病案号 1212419/});
  assert.equal(choice.textContent?.split('1212419').length,2);
  assert.match(choice.textContent||'',/ · 2 个版本/);
  assert.equal(screen.getByRole('link',{name:'合成科室'}).getAttribute('href'),'/patient-records/e?version=v1&detail=summary');
  fireEvent.click(choice);
  await waitFor(()=>assert.ok(screen.getByText(/第 1 版（2026\/01\/29） · 原件可查看/)));
  assert.equal(screen.getByRole('link',{name:'合成历史摘要'}).getAttribute('href'),'/patient-records/e?version=v2&detail=second-summary&start=3&end=9');
  assert.equal(screen.queryByText(/2026-01-29T10:00:00Z/),null);
  fireEvent.click(screen.getAllByRole('button',{name:'固定此版并新建对话'})[0]);
  await waitFor(()=>assert.deepEqual(paths,['/chat/new']));
  assert.equal(posts[0].body.session_type,'patient_record');assert.equal(posts[1].body.version_id,'v1');assert.equal(cancel,1);
  cleanup();posts.length=0;paths.length=0;
  let selected:any;
  render(<AppRouterContext.Provider value={router}><PatientRecordPicker open mode="select_material" sessionId="existing"
    onSelect={value=>{selected=value;}} onBound={()=>{throw new Error('selection must not bind');}} onClose={()=>cancel++}/></AppRouterContext.Provider>);
  await waitFor(()=>assert.ok(screen.getByRole('button',{name:/病案号 1212419/})));
  fireEvent.click(screen.getByRole('button',{name:/病案号 1212419/}));
  await waitFor(()=>assert.ok(screen.getAllByRole('button',{name:'选择此版'})[0]));
  fireEvent.click(screen.getAllByRole('button',{name:'选择此版'})[0]);
  await waitFor(()=>assert.equal(selected?.versionId,'v1'));
  assert.equal(selected.encounterId,'e');assert.equal(posts.length,0);assert.deepEqual(paths,[]);
  cleanup();
  render(<AppRouterContext.Provider value={router}><PatientRecordChat sessionId="s"/></AppRouterContext.Provider>);
  await waitFor(()=>assert.ok(screen.getByText(/济南市儿童医院 · 病案号 1212419 · 第 2 次住院 · 2026年01月29日 入院 · 当前固定第 1 版/)));
  assert.ok(screen.getByText(/已有第 2 版/));assert.ok(screen.getByText('查看就诊概况'));assert.ok(screen.getByText('查看记录'));assert.ok(screen.getByRole('button',{name:'搜索'}));assert.ok(screen.getByRole('button',{name:'读原文'}));
  assert.equal(screen.queryByText('上传附件'),null);
  fireEvent.click(screen.getByText('查看就诊概况'));
  await waitFor(()=>assert.match(screen.getByRole('alert').textContent||'',/查看就诊概况失败：服务器处理失败（HTTP 500）/));
  assert.equal(screen.queryByRole('region',{name:'病历原始记录'}),null);
  fireEvent.click(screen.getByText('用新版新建对话'));
  await waitFor(()=>assert.deepEqual(paths,['/chat/new']));assert.ok(posts.some(post=>post.body.version_id==='v2'));
  cleanup();console.log('PatientRecordPicker + PatientRecordChat DOM: passed');
}
main().catch(e=>{console.error(e);process.exitCode=1;});

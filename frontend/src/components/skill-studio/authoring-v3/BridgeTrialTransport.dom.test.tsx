/** Real saved-version TestRunner; only HTTP and persisted responses are synthetic. No browser/model/DB. */
import assert from 'node:assert/strict';
import {afterEach,test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
import {generated,detail,trialProgress} from './bridge-fixtures.test-support';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/',pretendToBeVisual:true});
for(const key of ['window','self','document','navigator','HTMLElement','HTMLInputElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','CustomEvent'] as const)Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.defineProperty(globalThis,'localStorage',{value:dom.window.localStorage,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),requestAnimationFrame:(cb:FrameRequestCallback)=>dom.window.setTimeout(()=>cb(0),0),cancelAnimationFrame:(id:number)=>dom.window.clearTimeout(id)});
const api=require('@/lib/api');
function mock(path:string,exports:unknown){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
let mode='success',recovered=0,readActualDetail=false,streamCancelled=false;const requests:{url:string;body:any}[]=[],attached:string[]=[],reads:string[]=[];
mock('@/lib/api',{...api,getSavedVersionPreview:async(...args:Parameters<typeof api.getSavedVersionPreview>)=>readActualDetail?api.getSavedVersionPreview(...args):detail('partial')});
mock('@/components/chat/PatientRecordPicker',{PatientRecordPicker:()=>null});
globalThis.fetch=async(url:any,init:any)=>{
  if(String(url).endsWith('/previews/run-synthetic')){reads.push(String(url));return new Response(JSON.stringify({success:true,data:{...detail('partial'),status:mode==='open-failure'?'failed':'running',packet_progress:trialProgress('followup')}}),{status:200,headers:{'content-type':'application/json'}});}
  requests.push({url:String(url),body:JSON.parse(init.body)});if(mode==='network')throw Error('synthetic dropped connection');
  const stream=mode==='open-failure'?new ReadableStream({cancel(){streamCancelled=true;}}):'';
  return new Response(stream,{status:200,headers:{'X-Run-Id':'run-synthetic'}});
};
const {BridgeTrialPanel}=require('./BridgeTrialPanel') as typeof import('./BridgeTrialPanel');
const {render,screen,fireEvent,cleanup,act}=require('@testing-library/react') as typeof import('@testing-library/react');
function Harness(){const [value,setValue]=React.useState<import('@/lib/api').SavedVersionPreviewDetail<unknown>|null>(null);return <BridgeTrialPanel version={generated} versionNumber={1} record={{encounterId:'encounter-a',versionId:'record-a',label:'合成病历甲'}} onRecord={()=>{}} columns={0} aspects={2} disabled={false} detail={value} onDetail={setValue} onBusyChange={()=>{}} recordPreview={async id=>{attached.push(id);}} onRecover={async()=>{recovered++;return detail('partial');}} onResult={()=>{}} history={[]} onHistory={()=>{}}/>;}
async function settle(){await act(async()=>{await new Promise(r=>setTimeout(r,35));});}
afterEach(()=>{cleanup();requests.length=0;attached.length=0;reads.length=0;mode='success';recovered=0;readActualDetail=false;streamCancelled=false;});
test('real TestRunner posts exact saved encounter without model parameters, input file fallback or auto publication',async()=>{render(<Harness/>);assert.equal(requests.length,0);fireEvent.click(screen.getByRole('button',{name:'开始试跑'}));await settle();assert.equal(requests.length,1);assert.match(requests[0].url,/\/skill-editor\/skill-synthetic\/versions\/version-one\/preview-stream$/);assert.deepEqual(requests[0].body,{inputs:{encounter:{encounter_id:'encounter-a',version_id:'record-a'}},input_files:[],supplementary_files:[],runtime_options:{}});assert.deepEqual(attached,['run-synthetic']);assert.ok(screen.getByRole('button',{name:'查看结果'}));});
test('real strict mode transport does not issue a duplicate preview POST',async()=>{render(<React.StrictMode><Harness/></React.StrictMode>);const start=screen.getByRole('button',{name:'开始试跑'});fireEvent.click(start);fireEvent.click(start);await settle();assert.equal(requests.length,1);});
test('a connection failure before receiving run ID requires recovery; rereading never creates another run',async()=>{mode='network';render(<Harness/>);fireEvent.click(screen.getByRole('button',{name:'开始试跑'}));await settle();assert.equal((screen.getByRole('button',{name:'开始试跑'}) as HTMLButtonElement).disabled,true);fireEvent.click(screen.getByRole('button',{name:'重新查看试跑状态'}));await settle();assert.equal(recovered,1);assert.equal(requests.length,1);assert.ok(screen.getByRole('button',{name:'查看结果'}));});
test('real preview HTTP decoder and TestRunner carry persisted stage projection through to the bridge progress display',async()=>{
  readActualDetail=true;render(<Harness/>);fireEvent.click(screen.getByRole('button',{name:'开始试跑'}));await settle();
  assert.equal(requests.length,1);assert.ok(reads.length>0);assert.match(reads[0],/\/skill-editor\/previews\/run-synthetic$/);
  assert.ok(screen.getByText('正在补充未完成项…'));assert.equal(screen.queryByText('已逐项检查'),null);
  assert.equal(screen.queryByRole('button',{name:'开始试跑'}),null);
});
test('a persisted failure retires the open stream and refreshes the trial panel',async()=>{
  mode='open-failure';readActualDetail=true;render(<Harness/>);
  fireEvent.click(screen.getByRole('button',{name:'开始试跑'}));await settle();
  assert.ok(screen.getByText(/这次试跑未能全部完成/));
  assert.equal(screen.queryByRole('heading',{name:/正在试跑/}),null);
  assert.equal(streamCancelled,true);
  assert.deepEqual(attached,['run-synthetic']);
  assert.equal(requests.length,1);
});

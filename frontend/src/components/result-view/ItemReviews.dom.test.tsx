import assert from 'node:assert/strict';
import {afterEach,test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>',{url:'http://127.0.0.1/'});
for (const [key,value] of Object.entries({window:dom.window,self:dom.window,document:dom.window.document,
  navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,
  Event:dom.window.Event,CustomEvent:dom.window.CustomEvent,localStorage:dom.window.localStorage,React,IS_REACT_ACT_ENVIRONMENT:true}))
  Object.defineProperty(globalThis,key,{value,writable:true,configurable:true});
const hash='a'.repeat(64), calls:any[]=[];
function initial(editable=true):any {return {report_hash:hash,editable,total:1,pending_count:1,items:[{item_key:'items/0',item_hash:'b'.repeat(64),
  title:'合成检查',conclusion:'有问题',reason:'合成原因',status:'pending',note:'',revision:0,user_label:null,updated_at:null,history:[]}]};}
let value=initial(),fail=false,reads=0;
const realApi=require('@/lib/api'),resolved=require.resolve('@/lib/api');
require.cache[resolved]={id:resolved,filename:resolved,loaded:true,exports:{...realApi,
  getItemReviews:async()=>{reads++;return JSON.parse(JSON.stringify(value));},
  saveItemReview:async(runId:string,body:any)=>{calls.push({runId,body});if(fail)throw new realApi.ApiRequestError(409,'conflict');
    value={...value,pending_count:body.status==='pending'?1:0,items:[{...value.items[0],status:body.status,note:body.note,
      revision:1,user_label:'演示复核人',updated_at:'2026-11-18T01:00:00Z',history:[{status:body.status,note:body.note,user_label:'演示复核人',updated_at:'2026-11-18T01:00:00Z',current_result:true}]}]};return value;},
}} as never;
const {render,screen,fireEvent,cleanup,act}=require('@testing-library/react');
const {ItemReviewProvider,ItemReviewControl}=require('./ItemReviews');
afterEach(()=>{cleanup();value=initial();calls.length=0;fail=false;reads=0;});
async function mount(reportHash=hash) {await act(async()=>render(<ItemReviewProvider runId="r" reportHash={reportHash}><p>原检查结论和出处</p><ItemReviewControl path="items/0"/></ItemReviewProvider>));}

test('saves a handling decision with the visible result hash and shows durable receipt/history',async()=>{
  await mount();fireEvent.change(screen.getByRole('combobox',{name:'处理状态'}),{target:{value:'resolved'}});
  fireEvent.change(screen.getByRole('textbox',{name:'处理说明'}),{target:{value:'已核对并补全说明'}});
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'保存处理'})));
  assert.deepEqual(calls[0],{runId:'r',body:{item_key:'items/0',item_hash:'b'.repeat(64),expected_revision:0,status:'resolved',note:'已核对并补全说明',item_index:undefined}});
  assert.ok(screen.getByText('待处理 0 条 / 共 1 条'));
  assert.match(screen.getByRole('region',{name:'复核处理：合成检查'}).textContent,/演示复核人.*已保存/);
  assert.ok(screen.getByText('处理记录（1）'));
  assert.ok(screen.getByText('原检查结论和出处'));
});
test('read-only readers see state and history, without editing controls',async()=>{
  value=initial(false);await mount();assert.equal(screen.queryByRole('combobox'),null);assert.equal(screen.queryByRole('textbox'),null);
  assert.ok(screen.getByText('待处理'));assert.ok(screen.getByText('当前账号只能查看复核记录。'));
});
test('fresh review metadata cannot authorize an old displayed report',async()=>{
  await mount('c'.repeat(64));assert.equal(screen.queryByRole('combobox'),null);
  assert.ok(screen.getByRole('alert').textContent.includes('刷新整个结果页'));assert.equal(calls.length,0);
});
test('a failed save keeps the unsaved choice visible and does not count it as handled',async()=>{
  await mount();fail=true;fireEvent.change(screen.getByRole('combobox'),{target:{value:'dismissed'}});
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'保存处理'})));
  assert.ok(screen.getByRole('alert'));assert.ok(screen.getByText('待处理 1 条 / 共 1 条'));
  assert.equal(screen.getByRole('combobox').value,'dismissed');
});

test('empty reports have no review progress bar or refresh action',async()=>{
  value={...initial(),total:0,pending_count:0,items:[]};await mount();
  assert.ok(!screen.queryByRole('region',{name:'复核进度'}));
  assert.ok(!screen.queryByRole('button',{name:'刷新复核状态'}));
});
test('writing reports cannot enable the check review wrapper',()=>{
  const {hasReviewableReport}=require('./ItemReviews');
  assert.equal(hasReviewableReport({encounter_ref:{version_id:'v'},issues:[],record_writing:{}}),false);
  assert.equal(hasReviewableReport({schema_version:'check_items/v1',items:[]}),true);
});
test('left pending list reflects saved handling status without a refresh action',async()=>{
  const {PendingList}=require('@/components/skill-run/packet-result/PendingList');
  const item={object_id:'obj',check_id:'check'};
  const report={items:[item]};
  const groups=[{key:'g',name:'合成对象',objectCount:1,dateRange:null,restCount:0,rows:[{
    key:'row',checkId:'check',checkLabel:'合成检查',category:'issue',word:'有问题',corresponding:[],records:[{item,date:null,tabLabel:'记录 1'}],
  }]}];
  await act(async()=>render(<ItemReviewProvider runId="r" reportHash={hash}>
    <PendingList groups={groups} report={report} selectedKey="row" filter={null} filterLabel="" onSelect={()=>{}} onClear={()=>{}}/>
    <ItemReviewControl path="items/0"/>
  </ItemReviewProvider>));
  const list=screen.getByRole('navigation',{name:'需要处理的项'});
  assert.match(list.textContent,/待处理/);
  fireEvent.change(screen.getByRole('combobox'),{target:{value:'confirmed'}});
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'保存处理'})));
  assert.match(list.textContent,/已确认问题/);
  assert.ok(screen.getByText('待处理 0 条 / 共 1 条'));
  assert.ok(!screen.queryByRole('button',{name:'刷新复核状态'}));
});
test('a merged list row reports mixed handling states for all original items',async()=>{
  value={...initial(),total:2,pending_count:1,items:[{...initial().items[0],status:'confirmed'},
    {...initial().items[0],item_key:'items/1',item_hash:'c'.repeat(64)}]};
  const {ItemReviewStatusBadge}=require('./ItemReviews');
  await act(async()=>render(<ItemReviewProvider runId="r" reportHash={hash}>
    <ItemReviewStatusBadge paths={['items/0','items/1']}/>
  </ItemReviewProvider>));
  assert.ok(screen.getByLabelText('复核状态：待处理 1 · 已确认问题 1'));
});
test('a save conflict rereads current handling state and asks for a new decision without retrying save',async()=>{
  await mount();fireEvent.change(screen.getByRole('combobox'),{target:{value:'dismissed'}});
  value={...value,pending_count:0,items:[{...value.items[0],revision:2,status:'confirmed'}]};fail=true;
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'保存处理'})));
  assert.equal(reads,2);assert.equal(calls.length,1);
  assert.equal(screen.getByRole('combobox').value,'confirmed');
  assert.match(screen.getByRole('alert').textContent,/本次修改未保存/);
});
test('a save conflict with a changed report keeps the full-page refresh instruction visible',async()=>{
  await mount();fireEvent.change(screen.getByRole('combobox'),{target:{value:'dismissed'}});
  value={...value,report_hash:'c'.repeat(64)};fail=true;
  await act(async()=>fireEvent.click(screen.getByRole('button',{name:'保存处理'})));
  assert.ok(!screen.queryByRole('combobox'));
  assert.match(screen.getByRole('alert').textContent,/本次修改未保存.*刷新整个结果页/);
  assert.equal(calls.length,1);
});

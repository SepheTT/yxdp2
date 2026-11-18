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
let value=initial(),fail=false;
const realApi=require('@/lib/api'),resolved=require.resolve('@/lib/api');
require.cache[resolved]={id:resolved,filename:resolved,loaded:true,exports:{...realApi,
  getItemReviews:async()=>JSON.parse(JSON.stringify(value)),
  saveItemReview:async(runId:string,body:any)=>{calls.push({runId,body});if(fail)throw new realApi.ApiRequestError(409,'conflict');
    value={...value,pending_count:body.status==='pending'?1:0,items:[{...value.items[0],status:body.status,note:body.note,
      revision:1,user_label:'演示复核人',updated_at:'2026-11-18T01:00:00Z',history:[{status:body.status,note:body.note,user_label:'演示复核人',updated_at:'2026-11-18T01:00:00Z',current_result:true}]}]};return value;},
}} as never;
const {render,screen,fireEvent,cleanup,act}=require('@testing-library/react');
const {ItemReviewProvider,ItemReviewControl}=require('./ItemReviews');
afterEach(()=>{cleanup();value=initial();calls.length=0;fail=false;});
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

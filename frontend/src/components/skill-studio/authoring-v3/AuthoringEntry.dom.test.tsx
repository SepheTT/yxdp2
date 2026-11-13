import assert from 'node:assert/strict';
import {afterEach,test} from 'node:test';
import React,{useState} from 'react';
import {JSDOM} from 'jsdom';
const dom=new JSDOM('<html><body></body></html>',{url:'http://localhost/skill-studio/create'});
for(const key of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver','Event','MouseEvent'] as const)
  Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
let described=0,filled=0,raw='',saving:Promise<boolean>|null=null;
const apiId=require.resolve('@/lib/api');
require.cache[apiId]={id:apiId,filename:apiId,loaded:true,exports:{draftAuthoringFormFromText:async()=>{described++;return {processing:'material',multi_step:false,name:'合成任务',sections:{},empty_sections:[],fallback:false,fallback_reason:null};}}} as any;
const {DescribeFirst}=require('./DescribeFirst');
const {CreationPlanCard}=require('./CreationPlanCard');
const {AuthoringProgressStatus}=require('./AuthoringProgressStatus');
const {render,screen,fireEvent,cleanup}=require('@testing-library/react');
function Input(){const [text,setText]=useState('');return <DescribeFirst text={text} onText={setText} disabled={false}
  materials={null} saveStatus="尚未保存" onResume={()=>{}} onSkip={()=>{}} onSave={async()=>{raw=text;return saving?await saving:true;}}
  onFill={()=>{filled++;}}/>;}
async function settle(){await React.act(async()=>{await new Promise(resolve=>setImmediate(resolve));});}
afterEach(()=>{cleanup();described=0;filled=0;raw='';saving=null;});
test('empty input and examples never overwrite author words without explicit replacement',async()=>{
  render(<Input/>);const box=screen.getByLabelText('你想让助手帮你做什么？') as HTMLTextAreaElement;
  assert.equal(box.value,'');fireEvent.change(box,{target:{value:'原话：不采用未说明的条件。'}});
  fireEvent.click(screen.getByRole('button',{name:'检查表格'}));assert.equal(box.value,'原话：不采用未说明的条件。');
  fireEvent.click(screen.getByRole('button',{name:'保留当前文字'}));assert.equal(box.value,'原话：不采用未说明的条件。');
  fireEvent.click(screen.getByRole('button',{name:'保存，稍后继续'}));await settle();assert.equal(raw,box.value);assert.equal(described,0);
});
test('organize waits for save and a failed save makes no model request',async()=>{
  let release!:(value:boolean)=>void;saving=new Promise(resolve=>{release=resolve;});render(<Input/>);
  fireEvent.change(screen.getByLabelText('你想让助手帮你做什么？'),{target:{value:'合成要求'}});
  fireEvent.click(screen.getByRole('button',{name:'帮我整理'}));await settle();assert.equal(described,0);
  await React.act(async()=>{release(false);});assert.equal(described,0);assert.equal(filled,0);
});
test('typing while saving prevents the stale intent from organizing new or old text',async()=>{
  let release!:(value:boolean)=>void;saving=new Promise(resolve=>{release=resolve;});render(<Input/>);
  const box=screen.getByLabelText('你想让助手帮你做什么？');fireEvent.change(box,{target:{value:'原要求'}});
  fireEvent.click(screen.getByRole('button',{name:'帮我整理'}));fireEvent.change(box,{target:{value:'新要求'}});
  await React.act(async()=>{release(true);});assert.equal(described,0);assert.equal(filled,0);
});
test('only an existing explicit unsupported signal on a saved draft shows the composite gap',()=>{
  const entry={original_text:'合成要求',route:'batch',suggestion:{processing:'encounter',multi_step:true,batch_plan:{unsupported_reason:'existing signal'}}};
  const view=render(<CreationPlanCard entry={entry} saved={false} onEdit={()=>{}}/>);
  assert.equal(screen.queryByText(/目前还不能把这些检查完整地一起完成/),null);
  view.rerender(<CreationPlanCard entry={entry} saved onEdit={()=>{}}/>);assert.ok(screen.getByText(/你写的要求已保存。目前还不能把这些检查完整地一起完成/));
  view.rerender(<CreationPlanCard entry={{original_text:'合成要求',route:'encounter',suggestion:{processing:'encounter',multi_step:true}}} saved onEdit={()=>{}}/>);
  assert.equal(screen.queryByText(/目前还不能把这些检查完整地一起完成/),null);
  assert.equal(screen.queryAllByRole('button').length,1);assert.equal(screen.queryByRole('button',{name:/逐条|整份|两样/}),null);
});
test('progress never fabricates administrator review or a successful trial',()=>{
  const view=render(<AuthoringProgressStatus saved trial="failed" reviewed="not_required" published={false} scope="仅本人"/>);
  assert.ok(screen.getByText('这次试用未完成'));assert.ok(screen.getByText('此类工作无需管理员核对'));
  assert.equal(screen.queryByText('管理员已核对'),null);assert.equal(screen.queryByText('已试一试'),null);
  view.rerender(<AuthoringProgressStatus saved trial="done" reviewed={false}/>);assert.ok(screen.getByText('等待管理员核对'));
  view.rerender(<AuthoringProgressStatus saved trial="done" reviewed published/>);assert.ok(screen.getByText('管理员已核对'));assert.ok(screen.getByText('已发布'));
});

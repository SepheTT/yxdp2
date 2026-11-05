import assert from 'node:assert/strict';
import { test, afterEach } from 'node:test';
import React, { useState } from 'react';
import { JSDOM } from 'jsdom';
import type { WorkflowAuthoringFormInput } from '@/lib/api';
const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/'});
for (const key of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver','Event','MouseEvent'] as const)
  Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
const apiId = require.resolve('@/lib/api');
require.cache[apiId] = {id:apiId,filename:apiId,loaded:true,exports:{getBatchFlowOptions:async () => [
  {skill_id:'a',version_id:'v1',object_kind:'table',name:'已有检查',version_label:'第一版',description:'只查输入材料'},
  {skill_id:'b',version_id:'v2',object_kind:'table',name:'已有检查',version_label:'第二版',description:'另一套检查'},
  {skill_id:'c',version_id:'v3',object_kind:'table',name:'正式检查',version_label:'authoring-revise',description:'已修订'},
  {skill_id:'d',version_id:'v4',object_kind:'table',name:'导入检查',version_label:'package-20261024055225',description:'已导入'},
]}} as any;
const errorsId = require.resolve('./use-authoring-form');
require.cache[errorsId] = {id:errorsId,filename:errorsId,loaded:true,exports:{formError:()=>'读取失败'}} as any;
const {BatchFlowCards} = require('./BatchFlowCards');
const {render,cleanup,screen,fireEvent,waitFor} = require('@testing-library/react');
afterEach(cleanup);
let value: WorkflowAuthoringFormInput;
let createCount = 0;
function Harness({unsupported = ''}: {unsupported?:string}) {
  const [form,setForm] = useState<WorkflowAuthoringFormInput>({mode:'workflow',name:'逐项检查',purpose:'原话',input:'',checks:'',steps:'',output:'',basis:'',notes:'',assets:[],basis_file_ids:[],
    cards:{schema_version:'workflow_cards/v1',form_revision:0,start_fields:[],steps:[],output_fields:[]},
    batch_plan:{object_kind:'table',grouping:'row',child_query:'已有检查',summary_requirement:'按科室统计',unsupported_reason:unsupported,original_text:'每行查完再按科室统计',confirmed:false}});
  value = form;
  return <BatchFlowCards form={form} disabled={false} onChange={setForm} onCreateSingle={()=>{createCount++;}} />;
}
test('ambiguous skill choices stay unselected; summary changes require a fresh confirmation',async()=>{
  render(<Harness/>);
  await screen.findByRole('option',{name:'已有检查 · 第二版'});
  assert.equal(value.batch_plan?.child_version_id,undefined);
  const confirm = screen.getByRole('checkbox'); assert.equal(confirm.disabled,true);
  fireEvent.change(screen.getByLabelText('每份使用哪个技能'),{target:{value:'b:v2'}});
  fireEvent.click(confirm);
  await waitFor(()=>assert.equal(value.batch_plan?.confirmed,true));
  assert.equal(value.batch_plan?.child_version_id,'v2');
  fireEvent.change(screen.getByLabelText('汇总要求'),{target:{value:'按问题统计'}});
  assert.equal(value.batch_plan?.confirmed,false);
  assert.equal(value.batch_plan?.original_text,'每行查完再按科室统计');
  fireEvent.click(screen.getByRole('button',{name:'没有合适的，先创建单份技能'})); assert.equal(createCount,1);
});
test('unsupported requests explain their scope and cannot be confirmed',async()=>{
  render(<Harness unsupported="还要求把报告发给别人"/>);
  await screen.findByRole('option',{name:'已有检查 · 第二版'});
  assert.match(screen.getByRole('alert').textContent,/发给别人/);
  assert.equal(screen.getByRole('checkbox').disabled,true);
});
test('ordinary authors see readable version labels instead of internal release codes',async()=>{
  render(<Harness/>);
  await screen.findByRole('option',{name:'已有检查 · 第二版'});
  assert.doesNotMatch(document.body.textContent || '',/authoring-revise|package-20261024055225/);
  assert.ok(screen.getByRole('option',{name:'正式检查 · 修订版'}));
  assert.ok(screen.getByRole('option',{name:'导入检查 · 导入版'}));
});

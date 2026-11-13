import assert from 'node:assert/strict';
import { test, afterEach } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<html><body></body></html>', {url:'http://localhost/'});
for (const key of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver','Event','MouseEvent'] as const)
  Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
function mock(path:string,exports:object) { const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as any; }
let runner:any;
const records = [{encounter_id:'record-a',version_id:'fixed-a',label:'第一份'}, {encounter_id:'record-b',version_id:'fixed-b',label:'第二份'}];
mock('@/lib/api', {BATCH_OBJECT_MAX:300,getSkillDetail:async()=>({visibility_scope:'user'}),getWorkflowV2Draft:async()=>({is_published:false}),listWorkflowV2TestRuns:async()=>({items:[]}),getWorkflowV2PublishReadiness:async()=>({publishable:false})});
mock('./use-authoring-form',{formError:()=> '操作未完成'});
mock('@/components/skill-editor/TestRunner',{__esModule:true,default:(props:any)=>{runner=props;return null;}});
mock('@/components/skill-run/TableReviewPrepare',{TableReviewPrepare:()=>null});
mock('@/components/skill-run/BatchReportCard',{BatchReportCard:()=>null});
mock('@/components/skill-run/RecordPicker',{
  RecordSelectionSummary:()=>null,
  RecordPicker:(props:any)=>props.open ? <button onClick={()=>props.onConfirm(records)}>确认这两份病历</button> : null,
});
const {BatchFlowTrialPanel}=require('./BatchFlowTrialPanel');
const {render,screen,fireEvent,waitFor,cleanup}=require('@testing-library/react');
afterEach(cleanup);
test('record trial sends a typed list of exact encounter versions to the real preview boundary',async()=>{
  render(<BatchFlowTrialPanel skillId="flow" versionId="flow-version" plan={{object_kind:'encounter',grouping:'unspecified',child_query:'检查',summary_requirement:'汇总',unsupported_reason:'',original_text:'逐份检查再汇总',confirmed:true,child_skill_id:'single',child_version_id:'published-single'}}/>);
  fireEvent.click(screen.getByRole('button',{name:'选择试跑病历'}));
  fireEvent.click(screen.getByRole('button',{name:'确认这两份病历'}));
  fireEvent.click(screen.getByRole('button',{name:'开始整批试跑'}));
  await waitFor(()=>assert.equal(runner.autoRunToken,1));
  assert.deepEqual(runner.inputs.encounters,[{encounter_id:'record-a',version_id:'fixed-a'},{encounter_id:'record-b',version_id:'fixed-b'}]);
  assert.equal(runner.savedVersionPreview,true);
  assert.equal(runner.runtimeOptions.workflow_v2_test_scope,'full_workflow');
});

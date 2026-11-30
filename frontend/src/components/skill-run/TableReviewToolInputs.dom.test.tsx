import assert from 'node:assert/strict';
import React from 'react';
import {JSDOM} from 'jsdom';
import type {TableInspection} from './table-review-types';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Element:dom.window.Element,Node:dom.window.Node,NodeFilter:dom.window.NodeFilter,DocumentFragment:dom.window.DocumentFragment,MutationObserver:dom.window.MutationObserver,File:dom.window.File,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),ResizeObserver:class{observe(){} unobserve(){} disconnect(){}},localStorage:{getItem:()=>null,setItem:()=>{},removeItem:()=>{}}})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,self:dom.window,IS_REACT_ACT_ENVIRONMENT:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
const base:TableInspection={sheets:['CSV','第二页'],columns:[{column:'A',label:'名称'},{column:'B',label:'编号'}],fields:{名称:'名称',编号:'编号'},mapping:{sheet:'CSV',header_rows:[1],data_start_row:2,column_mapping:{名称:'A',编号:'B'},mapping_version:'user-table-coordinates/v1'}};
const definitions=[{tool:'module_one',label:'模块一',inputs:[{key:'value',label:'输入值',required:true}]}];
let inspection:TableInspection;
const aliasPolicy = { grouping: 'group', group_key_field: '组号', group_continuation: 'previous',
  check_fields: {quantity: ['应查数量']} } as const;
let preparation: {table_columns?: {key:string;label:string;required:boolean}[]; batch_grouping?: string; table_input_policy?: typeof aliasPolicy} = {};
const starts:any[]=[]; const previews:any[]=[]; const streamRequests:any[]=[];
const realApi=require('@/lib/api');
mock('@/lib/api',{...realApi,
 getLibraryFile:async(id:string)=>({file_id:id,original_name:'synthetic.csv',file_size_bytes:20,lifecycle_status:'active',storage_status:'available',stored_file_exists:true}),
 uploadCaseFiles:async()=>['file'],inspectTableReview:async()=>inspection,
 previewTableReview:async(p:any)=>{previews.push(p);return {counts:{objects:1,rows:1,missing_group_keys:0},ready:true,material_hash:'hash',samples:[]};},
 startTableReview:async(p:any)=>{starts.push(p);return {run_id:'run'};},
 getSkillRunConfigV2:async()=>({skill_id:'batch',skill_name:'批量检查',skill_scope:'general',runtime_mode:'workflow',selected_version_id:'batch-v1',table_review_profile:'user_table_review/v1',can_run:true,input_schema:{fields:[]},skill_config_json:{},output_schema_json:{}, ...preparation}),
 getWorkflowV2Draft:async(skill_id:string,version_id:string)=>({skill_id,version_id,is_published:false,table_preparation:preparation}),
 getWorkflowV2PublishReadiness:async()=>({publishable:false}),getSkillDetail:async()=>({visibility_scope:'user'}),
 getSkillRunsMaintenanceStatus:async()=>null,getFeatureFlagsResult:async()=>({flags:{chat:false}}),
 listSkillBindings:async()=>[],listSkillDataTables:async()=>[],listRuleCollections:async()=>[],listSkills:async()=>[],
 listWorkflowV2TestRuns:async()=>({items:[],current_run_id:null,latest_run_id:null}),
 requestSavedVersionPreviewStream:async(...args:any[])=>{streamRequests.push(args);return {ok:false,status:409,text:async()=> 'synthetic stop'};},
});
mock('next/navigation',{useRouter:()=>({push:()=>{},replace:()=>{}})});
mock('@/lib/auth-context',{useAuth:()=>({user:{user_id:'author',role:'admin'}})});
mock('@/components/layout/header',{Header:()=>null});
const {render,fireEvent,waitFor,cleanup,configure}=require('@testing-library/react') as typeof import('@testing-library/react');
configure({asyncUtilTimeout:5000});
const {UnifiedSkillRunPage}=require('./UnifiedSkillRunPage');
const {TableReviewPrepare}=require('./TableReviewPrepare');
void(async()=>{
 let cases=0;
 // The old flow test workbench and batch trial panel retired; the run page is the only table host.
 {
  for(const mode of ['defaults','missing','legacy'] as const){
   starts.length=0;previews.length=0;streamRequests.length=0;
   inspection=structuredClone(base);
   if(mode!=='legacy')inspection={...inspection,tool_inputs:definitions,tool_bindings_default:mode==='defaults'?{module_one:{value:'名称'}}:{}};
   const view=render(<UnifiedSkillRunPage skillId="batch"/>);
   await waitFor(()=>assert.equal((view.getByLabelText('上传审核表') as HTMLInputElement).disabled,false));
   await React.act(async()=>{fireEvent.change(view.getByLabelText('上传审核表'),{target:{files:[new File(['名称\n项目'],'synthetic.csv')]}});});
   await waitFor(()=>assert.ok(view.getByLabelText('工作表')), {onTimeout:error=>new Error(`run/${mode}: ${error.message}`)});
   if(mode==='legacy')assert.equal(view.queryByText('平台能力需要的列'),null);
   else{
    assert.ok(view.getByText('平台能力需要的列'));
    assert.equal((view.getByLabelText('模块一 · 输入值') as HTMLSelectElement).value,mode==='defaults'?'名称':'');
    if(mode==='missing'){
     assert.equal((view.getByRole('button',{name:'预览审核对象'}) as HTMLButtonElement).disabled,true);
     assert.equal(starts.length+streamRequests.length,0);
     fireEvent.change(view.getByLabelText('模块一 · 输入值'),{target:{value:'名称'}});
    }
    // A user override must survive preview and reach the actual start request.
    fireEvent.change(view.getByLabelText('模块一 · 输入值'),{target:{value:'编号'}});
   }
   fireEvent.click(view.getByRole('button',{name:'预览审核对象'}));
   await waitFor(()=>assert.ok(view.getByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'})));
   fireEvent.click(view.getByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'}));
   await waitFor(()=>assert.equal((view.getByRole('button',{name:'开始运行'}) as HTMLButtonElement).disabled,false));
   fireEvent.click(view.getByRole('button',{name:'开始运行'}));
   await waitFor(()=>assert.equal(starts.length,1));
   assert.deepEqual(starts[0].mapping.tool_inputs,mode==='legacy'?undefined:{module_one:{value:'编号'}});
   cleanup();cases++;
  }
 }
 // A second inspection must use the new response, not the previous render's declarations/defaults.
 inspection={...structuredClone(base),tool_inputs:definitions,tool_bindings_default:{module_one:{value:'名称'}}};
 const view=render(<TableReviewPrepare generic skillId="batch" versionId="batch-v1" preselectedFileId="file"/>);
 await waitFor(()=>assert.equal((view.getByLabelText('模块一 · 输入值') as HTMLSelectElement).value,'名称'));
 inspection={...structuredClone(base),tool_inputs:definitions,tool_bindings_default:{module_one:{value:'编号'}}};
 fireEvent.change(view.getByLabelText('工作表'),{target:{value:'第二页'}});
 await waitFor(()=>assert.equal((view.getByLabelText('模块一 · 输入值') as HTMLSelectElement).value,'编号'));
 cleanup();
 // A hand-off (e.g. from Chat) names the brought-in file; a local upload does not repeat the native picker.
 inspection={...structuredClone(base),file_name:'对话里的表.xlsx'};
 const handed=render(<TableReviewPrepare generic skillId="batch" versionId="batch-v1" preselectedFileId="file"/>);
 await waitFor(()=>assert.ok(handed.getByRole('note').textContent?.includes('已带入文件：对话里的表.xlsx')));
 cleanup();
 const local=render(<TableReviewPrepare generic skillId="batch" versionId="batch-v1"/>);
 fireEvent.change(local.getByLabelText('上传审核表'),{target:{files:[new dom.window.File(['x'],'本地.csv')]}});
 await waitFor(()=>assert.ok(local.getByLabelText('工作表')));
 assert.equal(local.queryByText(/已带入文件/),null);
 cleanup();
 preparation = {batch_grouping:'group',table_input_policy:aliasPolicy,table_columns:['组号','应查数量'].map(key=>({key,label:key,required:true}))};
 {
  starts.length=0;previews.length=0;streamRequests.length=0;
  inspection={...base, columns:[{column:'A',label:'业务号'},{column:'B',label:'实际列'}],fields:{业务号:'业务号',实际列:'实际列'},
   mapping:{...base.mapping,column_mapping:{业务号:'A',实际列:'B'}}};
  const page = render(<UnifiedSkillRunPage skillId="batch"/>);
  const upload = await page.findByLabelText('上传审核表');
  await React.act(async()=>{fireEvent.change(upload,{target:{files:[new File(['业务号,实际列\n甲,2'],'aliases.csv')]}});});
  fireEvent.change(await page.findByLabelText('列对应：组号'),{target:{value:'A'}});
  fireEvent.change(page.getByLabelText('列对应：应查数量'),{target:{value:'B'}});
  fireEvent.click(page.getByRole('button',{name:'预览审核对象'}));
  fireEvent.click(await page.findByRole('checkbox',{name:'我已核对列对应、合并方式和每份材料'}));
  const start = page.getByRole('button',{name:'开始运行'}) as HTMLButtonElement;
  await waitFor(()=>assert.equal(start.disabled,false));
  fireEvent.click(start);
  await waitFor(()=>assert.equal(starts.length+streamRequests.length,1));
  const mapping = starts[0].mapping;
  assert.equal(previews[0].skill_version_id,'batch-v1');
  assert.deepEqual(mapping.column_mapping, {'组号':'A','应查数量':'B'});
  assert.equal(mapping.group_key_field,'组号');
  assert.equal(mapping.group_continuation,'previous');
  cleanup(); cases++;
 }
 console.log(`Table tool inputs DOM: ${cases+2} cases passed (run page, defaults, required guard, legacy, alias mapping, reinspection, hand-off)`);
})().catch(error=>{console.error(error);process.exitCode=1;});

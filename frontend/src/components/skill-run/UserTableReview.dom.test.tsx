import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Node:dom.window.Node,MutationObserver:dom.window.MutationObserver,File:dom.window.File,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
const previews:any[]=[];const prepared:any[]=[];const routes:string[]=[];let failure=false;let retries=0;
mock('next/navigation',{useRouter:()=>({push:(url:string)=>routes.push(url)})});
mock('@/lib/api',{
  uploadFiles:async()=>['file'],
  inspectTableReview:async()=>({sheets:['CSV'],columns:[{column:'A',label:'订单'},{column:'B',label:'价格'}],fields:{订单:'订单',价格:'价格'},mapping:{sheet:'CSV',header_rows:[1],data_start_row:2,column_mapping:{订单:'A',价格:'B'},mapping_version:'user-table-coordinates/v1',group_key_field:null}}),
  previewTableReview:async(p:any)=>{previews.push(p);return {counts:{objects:1,rows:2,missing_group_keys:0},ready:true,material_hash:'hash',samples:[{rows:[2,3],fields:{分组键:'x'},gaps:[],medications:[],object_rows:[{row:2,fields:{订单:'x',价格:'1'}},{row:3,fields:{订单:'x',价格:'2'}}]}]};},
  startTableReview:async()=>{throw new Error('Studio preparation must not start production');},
  getTableReviewSummary:async()=>({kind:'user_table_review/v1',owner_user_id:'test-owner',status:'success',completion:{notice:'完成 0/2 项，未完成原因：依据未核实；本次累计输入额度已用完'},counts:{total:1,需人工:1,...(failure?{technical_failures:1}:{})},items:[{item_index:0,group_key:'x',row_indices:[2,3],status:'需人工',result:{findings:[{verdict:'需人工',reason:'依据未核实',用户栏目:'差额',basis:[{kind:'record',row:2,column_name:'价格',value:'1',quote:'1'},{kind:'kb',document_name:'通用标准',page_no:4,source_ref:'source-one',quote:'真实原文'}]}]},child_run:{run_id:'child-run',skill_id:'child-skill',skill_version_id:'child-pin',source_refs:[]},tool_calls:[{tool:'search_skill_kb'}],deliveries:[]}]}),
  downloadTableReview:async()=>new Blob(['test']),cancelSkillRun:async()=>({}),continueBatchCheck:async()=>{retries++;failure=false;return {status:'queued'};}
});
const { canExecuteOwnedRun } = require('@/lib/auth-context');
mock('@/lib/auth-context', { useAuth: () => ({ user: { user_id: 'test-owner', role: 'member' } }), canExecuteOwnedRun });
const {render,fireEvent,waitFor,cleanup}=require('@testing-library/react') as typeof import('@testing-library/react');
const {TableReviewPrepare}=require('./TableReviewPrepare');
const {UserTableReviewSummary}=require('./UserTableReviewSummary');
void(async()=>{
  const view=render(<TableReviewPrepare generic skillId="skill" versionId="draft" onPrepared={(v:any)=>prepared.push(v)}/>);
  fireEvent.change(view.getByLabelText('上传审核表'),{target:{files:[new File(['订单,价格\nx,1'],'input.csv',{type:'text/csv'})]}});
  await waitFor(()=>assert.ok(view.getByLabelText('分组键列')));
  fireEvent.change(view.getByLabelText('分组键列'),{target:{value:'订单'}});
  fireEvent.click(view.getByRole('button',{name:'预览审核对象'}));
  await waitFor(()=>assert.equal(previews.length,1));
  assert.equal(previews[0].mapping.group_key_field,'订单');
  assert.match(view.container.textContent || '',/审核对象 1 个/);
  assert.doesNotMatch(view.container.textContent || '',/PPI/);
  assert.equal((view.getByRole('button',{name:'确认测试输入'}) as HTMLButtonElement).disabled,true);
  fireEvent.click(view.getByRole('checkbox'));
  fireEvent.click(view.getByRole('button',{name:'确认测试输入'}));
  await waitFor(()=>assert.equal(prepared.at(-1)?.materialHash,'hash'));
  assert.equal(prepared.at(-1)?.fileId,'file'); assert.equal(routes.length,0);
  fireEvent.change(view.getByLabelText('数据起始行'),{target:{value:'3'}});
  assert.equal(prepared.at(-1),null,'mapping edits invalidate confirmation');
  cleanup();
  const summary=render(<UserTableReviewSummary runId="run"/>);
  await waitFor(()=>assert.match(summary.container.textContent || '',/依据未核实/));
  assert.match(summary.container.textContent || '',/完成 0\/2 项/);
  assert.match(summary.container.textContent || '',/差额/);
  assert.match(summary.container.textContent || '',/原表第 2 行 · 价格/);
  assert.match(summary.container.textContent || '',/资料原文 · 通用标准 第4页/);
  assert.equal(summary.container.querySelector('blockquote p:nth-child(2)')?.textContent,'1');
  assert.ok(summary.getByText('展开依据（2）'));
  assert.match(summary.container.textContent || '',/资料原文/);
  assert.match(summary.container.textContent || '',/审核对象原文/);
  assert.match(summary.container.textContent || '',/search_skill_kb/);
  assert.doesNotMatch(summary.container.textContent || '',/PPI/);
  fireEvent.click(summary.getByText('技术详情（排查用）'));
  assert.equal(summary.getByRole('link',{name:'child-run'}).getAttribute('href'),'/skill-runs/child-run');
  cleanup();failure=true;
  const failed=render(<UserTableReviewSummary runId="failed-run"/>);
  await waitFor(()=>assert.ok(failed.getByRole('button',{name:'重跑失败对象'})));
  fireEvent.click(failed.getByRole('button',{name:'重跑失败对象'}));
  await waitFor(()=>assert.equal(retries,1));
  await waitFor(()=>assert.equal(failed.queryByRole('button',{name:'重跑失败对象'}),null));
  cleanup(); console.log('User table DOM: grouping, preview confirmation, draft inputs, invalidation, result and audit passed');
})().catch(e=>{console.error(e);process.exitCode=1;});

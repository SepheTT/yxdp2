import assert from 'node:assert/strict';
import {afterEach,test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom=new JSDOM('<!doctype html><html><body></body></html>',{url:'http://localhost/'});
for(const key of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver','File'] as const)
 Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,self:dom.window,IS_REACT_ACT_ENVIRONMENT:true});
const api=require('@/lib/api'); let uploads=0;
const id=require.resolve('@/lib/api');require.cache[id]={id,filename:id,loaded:true,exports:{...api,
 uploadCaseFiles:async()=>{uploads++;return ['f'];},
 inspectTableReview:async()=>({sheets:['CSV'],fields:{名称:'名称'},columns:[{column:'A',label:'名称'}],mapping:{sheet:'CSV',header_rows:[1],data_start_row:2,column_mapping:{名称:'A'},mapping_version:'user-table-coordinates/v1'}}),
 previewTableReview:async()=>{throw new api.ApiRequestError(422,'empty_data_rows');},
}} as never;
const nav=require.resolve('next/navigation'); require.cache[nav]={id:nav,filename:nav,loaded:true,exports:{useRouter:()=>({push:()=>{}})}} as never;
const {render,fireEvent,waitFor,cleanup}=require('@testing-library/react');
const {TableReviewPrepare}=require('./TableReviewPrepare');
afterEach(()=>{cleanup();uploads=0;});
test('EX-017 unsupported format names accepted types before uploading',async()=>{
 for (const [inputPolicy, accept, message] of [
  [undefined, '.xlsx,.csv', '请上传 XLSX 或 CSV 文件。'],
  [{grouping:'row',check_fields:{}}, '.xlsx,.csv,.tsv', '请上传 XLSX、CSV 或 TSV 文件。'],
 ] as const) {
  const view=render(<TableReviewPrepare skillId="s" versionId="v" inputPolicy={inputPolicy}/>);
  const input=view.getByLabelText('上传审核表');
  assert.equal(input.getAttribute('accept'),accept);
  fireEvent.change(input,{target:{files:[new File(['x'],'wrong.xyz')]}});
  await waitFor(()=>assert.equal(view.getByRole('alert').textContent,message));
  assert.equal(uploads,0);
  view.unmount();
 }
});
test('EX-013 empty rows explains how to correct the file or starting row',async()=>{
 const view=render(<TableReviewPrepare skillId="s" versionId="v" preselectedFileId="f"/>);
 await waitFor(()=>assert.ok(view.getByLabelText('工作表')));
 fireEvent.click(view.getByRole('button',{name:'预览审核对象'}));
 await waitFor(()=>assert.match(view.getByRole('alert').textContent,/没有数据行.*起始行/));
 assert.equal(view.queryByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'}),null);
});
test('supported table uploads use the shared case-material upload before inspection',async()=>{
 const view=render(<TableReviewPrepare skillId="s" versionId="v"/>);
 fireEvent.change(view.getByLabelText('上传审核表'),{target:{files:[new File(['名称\n合成'],'input.csv')]}});
 await waitFor(()=>assert.ok(view.getByLabelText('工作表')));
 assert.equal(uploads,1);
});

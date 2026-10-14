import assert from 'node:assert/strict';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom=new JSDOM('<html><body></body></html>');
for(const key of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver'] as const)Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
async function main(){
 const {render,cleanup}=await import('@testing-library/react');const {AnnotationList}=await import('./AnnotationList');const {SectionFields}=await import('./SectionFields');const {emptyForm}=await import('./form-content');
 const note=(id:string)=>({id,section:'purpose',field_key:'purpose',quote:'合成原文',kind:'suggestion',source:'model',problem:`问题${id}`,advice:`建议${id}`,related_locations:[],anchor:{status:'unique',start_utf16:0,end_utf16:4,matches:[]}});
 const state:any={annotations:[note('1'),note('2')],analysis:{analysis_id:'analysis',platform_issues:[],targets:[{target_id:'purpose',status:'completed',envelope:{projection:{},dependencies:{comparisons:[{status:'unknown',label:'住院病历需包含的内容说明',message:'当前结构、合同或映射尚无法核对；不能判断缺数据。'},{status:'missing',label:'需要填写的来源',message:'请填写来源'}]}}}]},ignored:new Set(),stale:false,failures:{},ignore:()=>{}};
 let view=render(<AnnotationList field="purpose" value="合成原文" state={state} selected={null} onSelect={()=>{}}/>);
 assert.equal(view.container.querySelectorAll('blockquote').length,1);assert.equal(view.getAllByText('合成原文').length,1);
 assert.equal(view.getAllByRole('button',{name:'忽略建议'}).length,3);
 assert.ok(view.getByText(/以下内容暂时无法自动核对：住院病历需包含的内容说明/));assert.equal(view.queryByText('当前结构、合同或映射尚无法核对；不能判断缺数据。'),null);cleanup();
 view=render(<SectionFields form={{...emptyForm,mode:'workflow'} as never} onChange={()=>{}} basis={null} checks={null} disabled={false} stepsSlot={<p>合成步骤</p>}/>);
 assert.match(view.getByRole('heading',{name:/处理步骤/}).textContent||'',/04/);
 for(const n of ['01','02','03','04','05'])assert.ok(view.getByText(n));cleanup();
 console.log('Analysis DOM: unknown is not advice, same source quoted once, actionable advice retained, sections 01-05 passed');
}
main().catch(e=>{console.error(e);process.exitCode=1});

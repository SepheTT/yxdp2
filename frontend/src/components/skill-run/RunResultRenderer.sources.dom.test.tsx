import assert from 'node:assert/strict';
import {afterEach, test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
import type {SkillRunDetail} from '@/lib/api';
import type {KnowledgeGroundingSource} from '@/lib/knowledge-grounding';

const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/skill-runs/r'});
for (const [key, value] of Object.entries({window:dom.window, document:dom.window.document, navigator:dom.window.navigator,
  HTMLElement:dom.window.HTMLElement, HTMLInputElement:dom.window.HTMLInputElement, Element:dom.window.Element,
  Node:dom.window.Node, NodeFilter:dom.window.NodeFilter, DocumentFragment:dom.window.DocumentFragment,
  MutationObserver:dom.window.MutationObserver, Event:dom.window.Event, CustomEvent:dom.window.CustomEvent,
  localStorage:dom.window.localStorage, getComputedStyle:dom.window.getComputedStyle.bind(dom.window),
  requestAnimationFrame:(cb:any)=>setTimeout(cb,0), cancelAnimationFrame:clearTimeout,
  ResizeObserver:class {observe(){} unobserve(){} disconnect(){}}, React, IS_REACT_ACT_ENVIRONMENT:true})) {
  Object.defineProperty(globalThis,key,{value, configurable:true, writable:true});
}
function mock(path:string, exports:object) {const id=require.resolve(path); require.cache[id]={id,filename:id,loaded:true,exports} as never;}
// Keep the real PDF preview dialog and its page controls. Only replace PDF drawing.
mock('next/dynamic',{__esModule:true,default:()=>function PdfDrawing({pageNumber,onDocumentLoadSuccess}:any) {
  React.useEffect(()=>{onDocumentLoadSuccess?.(9);},[]);
  return <div data-testid="pdf-drawing">PDF page {pageNumber}</div>;
}});
const sections=['用法用量','注意事项','禁忌','药物相互作用'];
const reads:unknown[][]=[];
const api=require('@/lib/api');
mock('@/lib/api',{...api,
  getLabelLibraryLabel:async(id:string)=>{reads.push(['label',id]);return {label_id:'test:1',package_version:'pkg-v1',
    sections:sections.map((section,i)=>({section,text:`原文${i+1}，完整章节${i+1}`,items:[]}))};},
  getSkillRunKnowledgeSourceMeta:async(...args:unknown[])=>{reads.push(['pdf-meta',...args]);return {preview_supported:'pdf',original_name:'合成指南.pdf'};},
  getSkillRunKnowledgeSourceDownloadUrl:()=>'/synthetic.pdf', userHeaders:()=>({}),
});
const {render,cleanup,fireEvent,screen}=require('@testing-library/react') as typeof import('@testing-library/react');
const {RunResultRenderer}=require('./RunResultRenderer');
const labels:KnowledgeGroundingSource[]=sections.map((section,i)=>({source_ref:`src${i+1}-token`,source_kind:'kb',
  document_id:'label:pkg-v1:test:1',document_name:'合成说明书',chunk_id:`test:1#${section}`,locator_kind:'chunk',
  excerpt:`原文${i+1}`,usage:'citation'}));
const pdfs:KnowledgeGroundingSource[]=[2,7].map((page,i)=>({source_ref:`src${i+5}-token`,source_kind:'kb',
  document_id:'pdf-doc',document_name:'合成指南',chunk_id:`chunk${i}`,page_no:page,locator_kind:'chunk',excerpt:'指南原文',usage:'citation'}));
function show(sources:KnowledgeGroundingSource[]) {return render(<RunResultRenderer detail={{run_id:'r',runner_scope:'general',
  status:'success',events:[],analysis_result:{output:'已核对正文'},knowledge_grounding:{status:'used',scope:'skill_kb',sources}} as SkillRunDetail}/>);}
async function openDocument(index:number) {fireEvent.click(screen.getAllByTestId('answer-source-chip')[index]);
  fireEvent.click(await screen.findByTestId('answer-source-open'));}
afterEach(()=>{cleanup();reads.length=0;});

test('one label document opens all four adopted chapters',async()=>{
  show(labels);assert.equal(screen.getAllByTestId('answer-source-chip').length,1);
  await openDocument(0);
  for(let i=1;i<=4;i++) await screen.findByText(`，完整章节${i}`,{exact:false});
  assert.equal(reads.some(r=>r[0]==='pdf-meta'),false);
});

test('a mixed label and PDF result keeps the real PDF dialog and access to another adopted page',async()=>{
  show([...labels,...pdfs]);await openDocument(1);
  await screen.findByTestId('knowledge-source-preview-dialog');
  await screen.findByText('PDF page 2');
  fireEvent.change(screen.getByRole('textbox',{name:'跳转页码'}),{target:{value:'7'}});
  fireEvent.click(screen.getByRole('button',{name:'跳转'}));
  await screen.findByText('PDF page 7');
  fireEvent.click(screen.getByRole('button',{name:'上一页'}));
  await screen.findByText('PDF page 6');
  assert.deepEqual(reads,[['pdf-meta','r','src5-token']]);
});

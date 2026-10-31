import assert from 'node:assert/strict';
import {test,afterEach} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom=new JSDOM('<html><body></body></html>',{url:'http://localhost/',pretendToBeVisual:true});
for(const key of ['window','document','navigator','HTMLElement','HTMLInputElement','HTMLTextAreaElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','MouseEvent','CustomEvent','KeyboardEvent','FocusEvent'] as const)Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window),requestAnimationFrame:dom.window.requestAnimationFrame.bind(dom.window),cancelAnimationFrame:dom.window.cancelAnimationFrame.bind(dom.window)});
dom.window.HTMLElement.prototype.scrollIntoView=()=>undefined;
globalThis.fetch=async()=>{throw Error('No real network');};
const api=require('@/lib/api');
const downloads:any[][]=[];
const rules={schema_version:'decision/v1',inputs:[],calculations:[],checks:[],manual:[],conclusion:{options:[],rows:[]}};
const form={name:'规则',processing:'material',assets:[],basis_file_ids:[],decision:rules};
const draft={form_draft_id:'d',revision:1,form,assist:{}};
const fake={...api,
  getAuthoringForm:async()=>draft,
  previewRuleRequest:async()=>({revision:1,files:[{name:'requirements.txt',content:'公开需求'},{name:'author-notes.txt',content:'PRIVATE_AUTHOR_NOTES'}],standards:[{file_id:'f',title:'来源待确认',sha256:'a'.repeat(64)}]}),
  downloadRuleRequest:async(...args:any[])=>{downloads.push(args);},
};
const ap=require.resolve('@/lib/api');require.cache[ap]={id:ap,filename:ap,loaded:true,exports:fake} as any;
const {render,screen,fireEvent,cleanup,waitFor}=require('@testing-library/react');
const {DecisionSource}=require('./DecisionSource');
const h=React.createElement;
afterEach(()=>{cleanup();downloads.length=0;});

test('download requires per-file selection and preview; cancel downloads nothing; revision expires',async()=>{
  const props={draft,dirty:false,disabled:false,onSaved:async()=>{},onNext:()=>{}};const view=render(h(DecisionSource,props));
  fireEvent.click(screen.getByRole('button',{name:'需要按固定评分标准打分？上传开发人员整理的规则包'}));
  fireEvent.click(screen.getByRole('button',{name:'申请整理规则'}));await screen.findByLabelText('预览 requirements.txt');
  assert.equal(screen.getByRole('button',{name:'确认并下载申请文件'}).disabled,true);fireEvent.click(screen.getByRole('button',{name:'取消预览'}));assert.equal(downloads.length,0);
  fireEvent.click(screen.getByRole('button',{name:'申请整理规则'}));await screen.findByLabelText('预览 requirements.txt');
  fireEvent.click(screen.getByLabelText('包含 requirements.txt'));
  fireEvent.click(screen.getByLabelText('我已逐文件预览，确认所选内容无患者或机构私密信息，资料来源合法且有权提供'));
  fireEvent.click(screen.getByRole('button',{name:'确认并下载申请文件'}));await waitFor(()=>assert.equal(downloads.length,1));
  assert.deepEqual(downloads[0][1].files,[{name:'requirements.txt',content:'公开需求'}]);assert.deepEqual(downloads[0][1].standards,[]);
  await waitFor(()=>assert.equal(screen.queryByLabelText('申请文件逐文件预览'),null));
  fireEvent.click(screen.getByRole('button',{name:'申请整理规则'}));await screen.findByLabelText('预览 requirements.txt');view.rerender(h(DecisionSource,{...props,draft:{...draft,revision:2}}));
  assert.ok(screen.getByText('草稿已修订，申请文件已过期，请重新预览。'));assert.equal(screen.getByRole('button',{name:'确认并下载申请文件'}).disabled,true);
});

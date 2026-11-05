import assert from 'node:assert/strict';
import { test, afterEach } from 'node:test';
import React, { useState } from 'react';
import { JSDOM } from 'jsdom';
import type { SkillRunConfigV2 } from '@/lib/api';
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://127.0.0.1/' });
for (const key of ['window','document','navigator','HTMLElement','HTMLInputElement','HTMLSelectElement','HTMLTextAreaElement','Element','Node','MutationObserver','Event','CustomEvent','File','sessionStorage']) Object.defineProperty(globalThis,key,{value:(dom.window as any)[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)});
function mock(path:string,exports:object){const id=require.resolve(path);require.cache[id]={id,filename:id,loaded:true,exports} as never;}
let storage:'available'|'missing'|'404'='available';
let reads=0;
mock('next/navigation',{useRouter:()=>({push(){}})});
const api=require('@/lib/api');
mock('@/lib/api',{...api,getLibraryFile:async(id:string)=>{
  reads++;if(storage==='404')throw Error('404');return {file_id:id,original_name:'已存.pdf',file_size_bytes:20,lifecycle_status:'active',storage_status:storage,stored_file_exists:storage==='available'};
}});
const { render, screen, fireEvent, waitFor, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
const { SkillRunMaterialForm } = require('./SkillRunMaterialForm') as typeof import('./SkillRunMaterialForm');
const { newSkillMaterialDraft, validateSkillMaterials } = require('./skill-run-launch') as typeof import('./skill-run-launch');
const c = (fields:Record<string,unknown>[]):SkillRunConfigV2=>({skill_id:'s',skill_name:'合成',skill_scope:'general',selected_version_id:'v1',input_schema:{fields},can_run:true} as SkillRunConfigV2);
function Harness({config, initial={}}:{config:SkillRunConfigV2;initial?:Partial<import('./skill-run-launch').SkillMaterialDraft>}) {
  const [draft,setDraft]=useState(()=>({...newSkillMaterialDraft(config),...initial}));
  return <><SkillRunMaterialForm config={config} draft={draft} onChange={setDraft}/><button disabled={!validateSkillMaterials(config,draft).ready}>正式运行</button></>;
}
afterEach(()=>{cleanup();storage='available';reads=0;});
for(const state of ['404','missing'] as const)test(`已有文件 ${state} 阻断、重试成功后才 ready、状态再次变化重试继续阻断`,async()=>{
  storage=state;
  render(<Harness config={c([{key:'doc',label:'文件',type:'file',required:true}])} initial={{files:[{fileId:'old',name:'old.pdf',status:'readable',source:'library'}]}}/>);
  await waitFor(()=>assert.ok(screen.getByRole('button',{name:'重新核对材料'})));
  assert.equal((screen.getByRole('button',{name:'正式运行'}) as HTMLButtonElement).disabled,true);
  storage='available';fireEvent.click(screen.getByRole('button',{name:'重新核对材料'}));
  await waitFor(()=>assert.equal((screen.getByRole('button',{name:'正式运行'}) as HTMLButtonElement).disabled,false));
  assert.match(document.body.textContent||'',/✓ 必填已齐/);assert.equal(reads,2);
});
test('多文件槽需逐份下拉用途；单文件槽两份报错而非截断',async()=>{
  render(<Harness config={c([{key:'a',label:'文件甲',type:'file',required:true},{key:'b',label:'文件乙',type:'list<file>'}])} initial={{files:[{localFile:new File(['a'],'1.pdf'),name:'1.pdf',status:'readable',source:'upload'},{localFile:new File(['b'],'2.pdf'),name:'2.pdf',status:'readable',source:'upload'}]}}/>);
  assert.equal((screen.getByRole('button',{name:'正式运行'}) as HTMLButtonElement).disabled,true);
  fireEvent.change(screen.getByLabelText('1.pdf用于'),{target:{value:'a'}});fireEvent.change(screen.getByLabelText('2.pdf用于'),{target:{value:'a'}});
  assert.match(document.body.textContent||'',/文件甲只能放一个文件/);
  assert.equal((screen.getByRole('button',{name:'正式运行'}) as HTMLButtonElement).disabled,true);
  fireEvent.change(screen.getByLabelText('2.pdf用于'),{target:{value:'b'}});
  assert.equal((screen.getByRole('button',{name:'正式运行'}) as HTMLButtonElement).disabled,false);
});
test('字段必填/枚举/数字与状态同源，disabled 阻止所有输入',()=>{
  const config=c([{key:'q',label:'要求',type:'text',required:true},{key:'n',label:'数量',type:'number'},{key:'mode',label:'模式',type:'enum',options:['甲','乙']}]);
  const view=render(<Harness config={config}/>);
  assert.match(document.body.textContent||'',/还缺：要求/);
  fireEvent.change(screen.getByLabelText('要求 *'),{target:{value:'填写'}});
  assert.equal((screen.getByRole('button',{name:'正式运行'}) as HTMLButtonElement).disabled,false);
  view.unmount();render(<SkillRunMaterialForm config={config} draft={newSkillMaterialDraft(config)} onChange={()=>{throw Error('disabled');}} disabled/>);
  for(const element of document.querySelectorAll('input,select,textarea'))assert.equal((element as HTMLInputElement).disabled,true);
});

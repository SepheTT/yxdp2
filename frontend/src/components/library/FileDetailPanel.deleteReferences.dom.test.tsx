/**
 * FileDetailPanel's document-content and document-knowledge boundaries.
 * Run with: npx tsx src/components/library/FileDetailPanel.documentKnowledge.dom.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  HTMLInputElement: dom.window.HTMLInputElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter,
  DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event,
  CustomEvent: dom.window.CustomEvent,
  FocusEvent: dom.window.FocusEvent,
  PointerEvent: dom.window.MouseEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.defineProperty(globalThis, "localStorage", {
  value: { getItem: () => "owner-1", setItem() {}, removeItem() {}, clear() {} },
  configurable: true,
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, {
    value() { return false; },
    configurable: true,
  });
}
Object.defineProperty(dom.window, "matchMedia", {
  value: () => ({ matches: false, addListener() {}, removeListener() {}, addEventListener() {}, removeEventListener() {} }),
  configurable: true,
});
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.defineProperty(globalThis, "requestAnimationFrame", {
  value: (callback: FrameRequestCallback) => setTimeout(() => callback(Date.now()), 0),
  configurable: true,
});
Object.defineProperty(globalThis, "cancelAnimationFrame", {
  value: (handle: number) => clearTimeout(handle),
  configurable: true,
});


const apiPath=require.resolve('@/lib/api');
const actual=require('@/lib/api');
let mode='blocked';
let deletes=0,changes=0,closes=0,checks=0;
const reason='被能力“合成能力”引用（能力版本依据资料）';
const detail={code:'FILE_REFERENCED',message:reason+'。请先解除引用。',delete_blockers:[{reference_type:'basis_material',skill_name:'合成能力',count:1,reason}]};
require.cache[apiPath]={id:apiPath,filename:apiPath,loaded:true,exports:{...actual,
  getFileReferences:async()=>({file_id:'one',skill_count:0,chat_count:0,review_count:0,document_knowledge_count:0}),
  listLibraryFolders:async()=>({folders:[]}),
  checkLibraryFileDelete:async()=>{checks++;if(mode==='network')throw new Error('检查失败');if(mode==='notfound')throw new actual.ApiRequestError(404,'FILE_NOT_FOUND','FILE_NOT_FOUND');if(mode==='denied')throw new actual.ApiRequestError(403,'PERMISSION_DENIED','PERMISSION_DENIED');return mode==='blocked'?{file_id:'one',can_delete:false,...detail}:{file_id:'one',can_delete:true};},
  deleteLibraryFile:async()=>{deletes++;if(mode==='drift')throw new actual.ApiRequestError(409,detail.message,'FILE_REFERENCED',undefined,detail);if(mode==='notfound-delete')throw new actual.ApiRequestError(404,'Not Found');if(mode==='denied-delete')throw new actual.ApiRequestError(403,'Forbidden');return {};},
}} as never;
const authPath=require.resolve('@/lib/auth-context');
require.cache[authPath]={id:authPath,filename:authPath,loaded:true,exports:{useAuth:()=>({user:{role:'member',user_id:'owner-1'}})}} as never;
const {default:FileDetailPanel}=require('./FileDetailPanel');
const file={file_id:'one',original_name:'合成资料.txt',file_size_bytes:20,visibility_scope:'user',owner_user_id:'owner-1',folder_id:null,source_channel:'library_upload',lifecycle_status:'active',created_at:'test',doc_id:null,stored_file_exists:true};
async function main(){
  const {render,fireEvent,waitFor,cleanup}=await import('@testing-library/react');
  const panel=()=>render(<FileDetailPanel file={file as any} category="my_files" onClose={()=>{closes++;}} onFileChanged={()=>{changes++;}} onFileUpdated={()=>{}}/>);
  // 删除 now lives at the bottom of the ⋯ menu.
  const openDelete=(view:ReturnType<typeof panel>)=>{
    fireEvent.keyDown(view.getByRole('button',{name:'更多操作'}),{key:'ArrowDown',code:'ArrowDown'});
    fireEvent.click(view.getByRole('menuitem',{name:'删除…'}));
  };
  let view=panel();openDelete(view);
  await waitFor(()=>assert.match(view.getByRole('alertdialog').textContent||'',/将被拦截 1 个/));
  assert.match(view.getByRole('alertdialog').textContent||'',/合成资料.txt：被能力“合成能力”引用/);
  assert.equal((view.getByRole('button',{name:'确认删除'}) as HTMLButtonElement).disabled,true);
  fireEvent.click(view.getByRole('button',{name:'确认删除'}));assert.equal(deletes,0);
  fireEvent.click(view.getByRole('button',{name:'取消'}));assert.equal(deletes,0);cleanup();

  mode='allowed';view=panel();openDelete(view);
  await waitFor(()=>assert.equal((view.getByRole('button',{name:'确认删除'}) as HTMLButtonElement).disabled,false));
  assert.match(view.getByRole('alertdialog').textContent||'',/将被拦截 0 个/);
  fireEvent.click(view.getByRole('button',{name:'确认删除'}));
  await waitFor(()=>assert.equal(changes,1));assert.equal(deletes,1);assert.equal(closes,1);cleanup();

  mode='allowed';view=panel();openDelete(view);
  await waitFor(()=>assert.equal((view.getByRole('button',{name:'确认删除'}) as HTMLButtonElement).disabled,false));
  mode='drift';fireEvent.click(view.getByRole('button',{name:'确认删除'}));
  await waitFor(()=>assert.match(view.getByRole('alert').textContent||'',/合成资料.txt：被能力“合成能力”引用/));
  assert.ok(view.getByRole('alertdialog'));assert.equal(changes,1);assert.equal(closes,1);
  assert.equal((view.getByRole('button',{name:'确认删除'}) as HTMLButtonElement).disabled,true);cleanup();

  mode='network';view=panel();openDelete(view);
  await waitFor(()=>assert.match(view.getByRole('alert').textContent||'',/检查失败/));
  assert.equal((view.getByRole('button',{name:'确认删除'}) as HTMLButtonElement).disabled,true);
  assert.equal(deletes,2);assert.equal(checks,4);cleanup();
  for(const [failure,label] of [['notfound','文件不存在或你无权查看'],['denied','没有删除权限']]){
    mode=failure;view=panel();openDelete(view);
    await waitFor(()=>assert.ok((view.getByRole('alert').textContent||'').includes('合成资料.txt：'+label)));
    assert.equal((view.getByRole('button',{name:'确认删除'}) as HTMLButtonElement).disabled,true);
    assert.equal(deletes,2);assert.equal(changes,1);assert.equal(closes,1);cleanup();
  }
  for(const [failure,label] of [['notfound-delete','文件不存在或你无权查看'],['denied-delete','没有删除权限']]){
    mode='allowed';view=panel();openDelete(view);
    await waitFor(()=>assert.equal((view.getByRole('button',{name:'确认删除'}) as HTMLButtonElement).disabled,false));
    mode=failure;fireEvent.click(view.getByRole('button',{name:'确认删除'}));
    await waitFor(()=>assert.ok((view.getByRole('alert').textContent||'').includes('合成资料.txt：'+label)));
    assert.ok(view.getByRole('alertdialog'));assert.equal(changes,1);assert.equal(closes,1);cleanup();
  }
  assert.equal(deletes,4);assert.equal(checks,8);
  console.log('Single delete reference DOM: 8 scenarios passed.');
}
void main().catch(error=>{console.error(error);process.exitCode=1;});

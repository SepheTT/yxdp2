import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';

const dom = new JSDOM('<!doctype html><html><body></body></html>', {url:'http://localhost/'});
for (const [key,value] of Object.entries({window:dom.window,self:dom.window,document:dom.window.document,
  navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,HTMLInputElement:dom.window.HTMLInputElement,
  Element:dom.window.Element,Node:dom.window.Node,NodeFilter:dom.window.NodeFilter,
  DocumentFragment:dom.window.DocumentFragment,MutationObserver:dom.window.MutationObserver,
  Event:dom.window.Event,CustomEvent:dom.window.CustomEvent,getComputedStyle:dom.window.getComputedStyle.bind(dom.window)})) {
  Object.defineProperty(globalThis,key,{value,configurable:true});
}
for (const name of ["scrollIntoView", "hasPointerCapture", "setPointerCapture", "releasePointerCapture"]) {
  Object.defineProperty(dom.window.HTMLElement.prototype, name, { value() { return false; }, configurable: true });
}
Object.defineProperty(globalThis, "ResizeObserver", {
  value: class { observe() {} disconnect() {} unobserve() {} },
  configurable: true,
});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
const {render,fireEvent,waitFor,cleanup,act} = require('@testing-library/react') as typeof import('@testing-library/react');
const apiPath = require.resolve('@/lib/api');
const actual = require('@/lib/api');

const files = [
  {file_id:'one',folder_id:'parent',doc_id:null,original_name:'合成附件.txt',owner_user_id:'owner',visibility_scope:'user',lifecycle_status:'active',source_channel:'library_upload',file_size_bytes:20},
  {file_id:'two',folder_id:'parent',doc_id:'d2',original_name:'合成指南.pdf',owner_user_id:'owner',visibility_scope:'user',lifecycle_status:'active',source_channel:'library_upload',file_size_bytes:20},
  {file_id:'other',doc_id:'d3',original_name:'他人共享.pdf',owner_user_id:'other',visibility_scope:'shared',lifecycle_status:'active',source_channel:'library_upload',file_size_bytes:20},
];
const folders = [
  {folder_id:'parent',folder_name:'上级',visibility_scope:'user',owner_user_id:'owner',parent_folder_id:null},
  {folder_id:'child',folder_name:'下级',visibility_scope:'user',owner_user_id:'owner',parent_folder_id:'parent'},
  {folder_id:'foreign',folder_name:'他人目录',visibility_scope:'user',owner_user_id:'other',parent_folder_id:null},
  {folder_id:'system',folder_name:'系统目录',visibility_scope:'system',owner_user_id:'system',parent_folder_id:null},
];
const requests: string[]=[];
let referencedCheck='', referencedDelete='';
const referenceDetail={code:'FILE_REFERENCED',message:'被能力“合成能力”引用（知识库来源/依据资料）。请先解除引用。',delete_blockers:[{reference_type:'knowledge_source',skill_name:'合成能力',skill_id:'synthetic-skill',count:1,reason:'被能力“合成能力”引用（知识库来源/依据资料）'}]};
let checkFailure='two', deleteFailure='', moveFailure='two', foldersFail=false, loads=0;
let missingCheck='', missingDelete='', missingMove='';
const denied=()=>Object.assign(new Error('PERMISSION_DENIED'),{status:403});
const missing=()=>new actual.ApiRequestError(404,'Not Found');
require.cache[apiPath]={id:apiPath,filename:apiPath,loaded:true,exports:{...actual,
  listLibraryFiles:async()=>{loads++;return {items:files,total:files.length,page:1,page_size:20};},
  listLibraryFolders:async()=>{if(foldersFail)throw denied();return {folders};},
  checkLibraryFileDelete:async(id:string)=>{requests.push('check:'+id);if(id===missingCheck)throw missing();if(id===checkFailure)throw denied();if(id===referencedCheck)return {file_id:id,can_delete:false,...referenceDetail};return {file_id:id,can_delete:true};},
  deleteLibraryFile:async(id:string)=>{requests.push('delete:'+id);if(id===missingDelete)throw missing();if(id===deleteFailure)throw denied();if(id===referencedDelete)throw new actual.ApiRequestError(409,referenceDetail.message,'FILE_REFERENCED',undefined,referenceDetail);return {};},
  patchLibraryFile:async(id:string,body:any)=>{requests.push('move:'+id+':'+body.folder_id);if(id===missingMove)throw missing();if(id===moveFailure)throw denied();return {};},
}} as never;
const {default:FileTable}=require('./FileTable');
const {default:BatchFileActions}=require('./BatchFileActions');
const selectFiles=(view:any)=>{fireEvent.click(view.getByRole('checkbox',{name:'选择 合成附件.txt'}));fireEvent.click(view.getByRole('checkbox',{name:'选择 合成指南.pdf'}));};
const openMoveTarget=async(view:any)=>{
  await waitFor(()=>assert.ok(view.getByRole('combobox',{name:'目标目录'})));
  fireEvent.keyDown(view.getByRole('combobox',{name:'目标目录'}),{key:'ArrowDown'});
  await waitFor(()=>assert.ok(view.getByRole('option',{name:'不放进目录（未归类）'})));
};
const optionLabels=(view:any)=>view.getAllByRole('option').map((option:HTMLElement)=>option.textContent||'');
const table=()=>render(<FileTable currentUserId="owner" category="my_files" folderId="parent" scope="user" selectedFileId={null} onSelectFile={()=>{}} refreshKey={0}/>);
async function main(){
  let view=table();
  await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));
  assert.equal((view.getByRole('checkbox',{name:'选择 他人共享.pdf'}) as HTMLInputElement).disabled,true);
  selectFiles(view);
  fireEvent.click(view.getByRole('button',{name:'移动到目录'}));
  await openMoveTarget(view);
  const labels=optionLabels(view);
  assert.ok(labels.some((label:string)=>label.includes('上级 / 下级')));
  assert.ok(!labels.some((label:string)=>/他人目录|系统目录/.test(label)));
  fireEvent.click(view.getByRole('option',{name:'上级 / 下级'}));
  const confirm=view.getByRole('button',{name:'确认移动'});
  fireEvent.click(confirm);fireEvent.click(confirm);
  await waitFor(()=>assert.match(view.getByRole('status').textContent||'',/成功 1 个，失败 1 个/));
  assert.match(view.getByRole('status').textContent||'',/合成附件.txt：移动成功/);
  assert.match(view.getByRole('status').textContent||'',/合成指南.pdf：没有移动权限/);
  assert.equal(requests.filter(r=>r==='move:one:child').length,1);
  assert.equal(requests.filter(r=>r==='move:two:child').length,1);
  assert.equal((view.getByRole('checkbox',{name:'选择 合成附件.txt'}) as HTMLInputElement).checked,false);
  assert.equal((view.getByRole('checkbox',{name:'选择 合成指南.pdf'}) as HTMLInputElement).checked,true);
  assert.ok(loads>=2);
  cleanup();requests.length=0;

  view=table();await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));selectFiles(view);
  fireEvent.click(view.getByRole('button',{name:'删除'}));
  await waitFor(()=>assert.ok(view.getByRole('alertdialog')));
  assert.match(view.getByRole('alertdialog').textContent||'',/将删除 1 个，不能删除 1 个/);
  assert.match(view.getByRole('alertdialog').textContent||'',/合成指南.pdf：没有删除权限/);
  assert.equal(requests.filter(r=>r.startsWith('delete:')).length,0);
  fireEvent.click(view.getByRole('button',{name:'取消'}));
  assert.equal(requests.filter(r=>r.startsWith('delete:')).length,0);
  fireEvent.click(view.getByRole('button',{name:'删除'}));
  await waitFor(()=>assert.ok(view.getByRole('button',{name:'确认删除 1 个文件'})));
  fireEvent.click(view.getByRole('button',{name:'确认删除 1 个文件'}));
  await waitFor(()=>assert.match(view.getByRole('status').textContent||'',/删除完成：成功 1 个，失败 1 个/));
  assert.deepEqual(requests.filter(r=>r.startsWith('delete:')),['delete:one']);
  cleanup();requests.length=0;

  checkFailure='';deleteFailure='one';
  view=table();await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));selectFiles(view);
  fireEvent.click(view.getByRole('button',{name:'删除'}));
  await waitFor(()=>assert.ok(view.getByRole('button',{name:'确认删除 2 个文件'})));
  fireEvent.click(view.getByRole('button',{name:'确认删除 2 个文件'}));
  await waitFor(()=>assert.match(view.getByRole('status').textContent||'',/删除完成：成功 1 个，失败 1 个/));
  assert.deepEqual(requests.filter(r=>r.startsWith('delete:')),['delete:one','delete:two']);
  assert.match(view.getByRole('status').textContent||'',/合成附件.txt：没有删除权限/);
  cleanup();requests.length=0;

  checkFailure='one';view=table();await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));
  fireEvent.click(view.getByRole('checkbox',{name:'选择 合成附件.txt'}));fireEvent.click(view.getByRole('button',{name:'删除'}));
  await waitFor(()=>assert.ok(view.getByRole('button',{name:'知道了'})));
  assert.equal(view.queryByRole('button',{name:'确认删除 0 个文件'}),null);
  assert.ok(view.getByText('所选文件不能删除'));
  assert.doesNotMatch(view.getByRole('alertdialog').textContent||'',/内容发布管理|对话附件还会清理/);
  cleanup();

  foldersFail=true;view=table();await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));
  fireEvent.click(view.getByRole('checkbox',{name:'选择 合成附件.txt'}));fireEvent.click(view.getByRole('button',{name:'移动到目录'}));
  await waitFor(()=>assert.match(view.getByRole('alert').textContent||'',/没有操作权限/));
  assert.equal(view.queryByRole('alertdialog'),null);cleanup();foldersFail=false;

  let refreshes=0;let successful:string[]=[];
  view=render(<BatchFileActions files={[files[0],{...files[1],source_channel:'system_kb_upload',visibility_scope:'system'}] as any} currentUserId="admin" isAdmin category="my_files" scope="user" disabled={false} onBusyChange={()=>{}} onComplete={async (ids:string[])=>{refreshes++;successful=ids;}}/>);
  fireEvent.click(view.getByRole('button',{name:'移动到目录'}));
  await openMoveTarget(view);
  assert.ok(optionLabels(view).some((label:string)=>label.includes('他人目录')));
  fireEvent.click(view.getByRole('option',{name:'不放进目录（未归类）'}));
  fireEvent.click(view.getByRole('button',{name:'确认移动'}));
  await waitFor(()=>assert.match(view.getByRole('status').textContent||'',/文件不在当前分类或范围，未移动/));
  assert.equal(refreshes,1);assert.deepEqual(successful,['one']);assert.ok(requests.includes('move:one:null'));cleanup();

  view=render(<FileTable category="my_files" folderId={null} scope="user" selectedFileId={null} onSelectFile={()=>{}} refreshKey={0}/>);
  await waitFor(()=>assert.ok(view.getByTestId('library-file-row-one')));
  assert.equal(view.queryByRole('button',{name:'删除'}),null);
  assert.equal(view.queryByRole('checkbox'),null);cleanup();
  checkFailure='';deleteFailure='';referencedCheck='two';requests.length=0;
  view=table();await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));selectFiles(view);
  fireEvent.click(view.getByRole('button',{name:'删除'}));
  await waitFor(()=>assert.match(view.getByRole('alertdialog').textContent||'',/将被拦截 1 个/));
  assert.match(view.getByRole('alertdialog').textContent||'',/合成指南.pdf：被能力“合成能力”引用（知识库来源/);
  assert.match(view.getByRole('alertdialog').textContent||'',/解除引用/);
  assert.equal(view.getByRole('link',{name:'合成能力'}).getAttribute('href'),'/skills/synthetic-skill');
  fireEvent.click(view.getByRole('button',{name:'确认删除 1 个文件'}));
  await waitFor(()=>assert.match(view.getByRole('status').textContent||'',/成功 1 个，失败 1 个/));
  assert.match(view.getByRole('status').textContent||'',/合成指南.pdf：被能力“合成能力”引用/);
  assert.deepEqual(requests.filter(r=>r.startsWith('delete:')),['delete:one']);cleanup();

  referencedCheck='';referencedDelete='one';requests.length=0;
  view=table();await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));selectFiles(view);
  fireEvent.click(view.getByRole('button',{name:'删除'}));
  await waitFor(()=>assert.ok(view.getByRole('button',{name:'确认删除 2 个文件'})));
  fireEvent.click(view.getByRole('button',{name:'确认删除 2 个文件'}));
  await waitFor(()=>assert.match(view.getByRole('status').textContent||'',/成功 1 个，失败 1 个/));
  assert.match(view.getByRole('status').textContent||'',/合成附件.txt：被能力“合成能力”引用/);
  assert.deepEqual(requests.filter(r=>r.startsWith('delete:')),['delete:one','delete:two']);cleanup();
  referencedDelete='';checkFailure='two';deleteFailure='';missingCheck='one';requests.length=0;
  view=table();await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));selectFiles(view);
  fireEvent.click(view.getByRole('button',{name:'删除'}));
  await waitFor(()=>assert.ok(view.getByRole('button',{name:'知道了'})));
  assert.match(view.getByRole('alertdialog').textContent||'',/合成附件.txt：文件不存在或你无权查看/);
  assert.match(view.getByRole('alertdialog').textContent||'',/合成指南.pdf：没有删除权限/);
  assert.equal(view.queryByRole('button',{name:'确认删除 0 个文件'}),null);
  assert.deepEqual(requests,['check:one','check:two']);cleanup();

  missingCheck='';checkFailure='';missingDelete='one';requests.length=0;
  view=table();await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));selectFiles(view);
  fireEvent.click(view.getByRole('button',{name:'删除'}));
  await waitFor(()=>assert.ok(view.getByRole('button',{name:'确认删除 2 个文件'})));
  fireEvent.click(view.getByRole('button',{name:'确认删除 2 个文件'}));
  await waitFor(()=>assert.match(view.getByRole('status').textContent||'',/成功 1 个，失败 1 个/));
  assert.match(view.getByRole('status').textContent||'',/合成附件.txt：文件不存在或你无权查看/);
  assert.deepEqual(requests.filter(r=>r.startsWith('delete:')),['delete:one','delete:two']);cleanup();

  missingDelete='';missingMove='one';requests.length=0;
  view=table();await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));selectFiles(view);
  fireEvent.click(view.getByRole('button',{name:'移动到目录'}));
  await waitFor(()=>assert.ok(view.getByRole('button',{name:'确认移动'})));
  fireEvent.click(view.getByRole('button',{name:'确认移动'}));
  await waitFor(()=>assert.match(view.getByRole('status').textContent||'',/成功 0 个，失败 2 个/));
  assert.match(view.getByRole('status').textContent||'',/合成附件.txt：文件不存在或你无权查看/);
  assert.match(view.getByRole('status').textContent||'',/合成指南.pdf：没有移动权限/);
  assert.deepEqual(requests.filter(r=>r.startsWith('move:')),['move:one:null','move:two:null']);cleanup();
  missingMove='';requests.length=0;
  view=table();await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));
  const disabledDelete=view.getByRole('button',{name:'删除'});
  assert.equal((disabledDelete as HTMLButtonElement).disabled,true);
  assert.doesNotMatch(disabledDelete.className,/destructive|danger/);
  selectFiles(view);fireEvent.click(view.getByRole('button',{name:'移动到目录'}));
  await openMoveTarget(view);
  fireEvent.click(view.getByRole('option',{name:'上级'}));
  assert.equal((view.getByRole('button',{name:'确认移动'}) as HTMLButtonElement).disabled,true);
  assert.ok(view.getByText('所选文件已在目标目录，无需移动。'));assert.equal(requests.filter(r=>r.startsWith('move:')).length,0);cleanup();
  console.log('Batch move/delete DOM: 13 scenarios passed.');
}
void main().catch(e=>{console.error(e);process.exitCode=1;});

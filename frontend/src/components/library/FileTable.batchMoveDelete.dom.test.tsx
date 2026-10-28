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
const table=()=>render(<FileTable currentUserId="owner" category="my_files" folderId="parent" scope="user" selectedFileId={null} onSelectFile={()=>{}} refreshKey={0}/>);
async function main(){
  let view=table();
  await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));
  assert.equal((view.getByRole('checkbox',{name:'选择 他人共享.pdf'}) as HTMLInputElement).disabled,true);
  selectFiles(view);
  fireEvent.click(view.getByRole('button',{name:'移动'}));
  await waitFor(()=>assert.ok(view.getByRole('combobox',{name:'目标目录'})));
  const options=view.getByRole('combobox',{name:'目标目录'});
  assert.match(options.textContent||'',/上级 \/ 下级/);
  assert.doesNotMatch(options.textContent||'',/他人目录|系统目录/);
  fireEvent.change(options,{target:{value:'child'}});
  const confirm=view.getByRole('button',{name:'确认移动'});
  fireEvent.click(confirm);fireEvent.click(confirm);
  await waitFor(()=>assert.match(view.getByRole('status').textContent||'',/成功 1 个，失败 1 个/));
  assert.match(view.getByRole('status').textContent||'',/合成附件.txt：移动成功/);
  assert.match(view.getByRole('status').textContent||'',/合成指南.pdf：没有移动权限/);
  assert.equal(requests.filter(r=>r==='move:one:child').length,1);
  assert.equal(requests.filter(r=>r==='move:two:child').length,1);
  // 结果现在是弹窗（modal）：先把弹窗关掉，才能查下面的列表状态。
  fireEvent.click(view.getByRole('button',{name:'知道了'}));
  assert.equal((view.getByRole('checkbox',{name:'选择 合成附件.txt'}) as HTMLInputElement).checked,false);
  assert.equal((view.getByRole('checkbox',{name:'选择 合成指南.pdf'}) as HTMLInputElement).checked,true);
  assert.ok(loads>=2);
  cleanup();requests.length=0;

  // 2026-10-18 用户口径：批量「删除」入口恢复到「移动」后面（10-17 曾整体去掉），
  // 三颗按钮（修改类型 / 移动 / 删除）一起排在「更多筛选」右边。
  foldersFail=true;view=table();await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));
  fireEvent.click(view.getByRole('checkbox',{name:'选择 合成附件.txt'}));fireEvent.click(view.getByRole('button',{name:'移动'}));
  await waitFor(()=>assert.match(view.getByRole('alert').textContent||'',/没有操作权限/));
  assert.equal(view.queryByRole('alertdialog'),null);cleanup();foldersFail=false;

  // 删除链路：勾选后点「删除」→ 确认弹窗 → 结果弹窗。
  view=table();await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));
  assert.equal((view.getByRole('button',{name:'删除'}) as HTMLButtonElement).disabled,true,'未选文件时删除不可点');
  selectFiles(view);
  assert.equal((view.getByRole('button',{name:'删除'}) as HTMLButtonElement).disabled,false);
  fireEvent.click(view.getByRole('button',{name:'删除'}));
  await waitFor(()=>assert.ok(view.getByRole('alertdialog')));
  fireEvent.click(view.getByRole('button',{name:/确认删除/}));
  await waitFor(()=>assert.match(view.getByRole('status').textContent||'',/删除完成：成功 1 个，失败 1 个/));
  assert.match(view.getByRole('status').textContent||'',/合成指南.pdf：没有删除权限/);
  assert.ok(requests.includes('check:one') && requests.includes('delete:one'));
  fireEvent.click(view.getByRole('button',{name:'知道了'}));cleanup();requests.length=0;

  let refreshes=0;let successful:string[]=[];
  view=render(<BatchFileActions files={[files[0],{...files[1],source_channel:'system_kb_upload',visibility_scope:'system'}] as any} currentUserId="admin" isAdmin category="my_files" scope="user" disabled={false} onBusyChange={()=>{}} onComplete={async (ids:string[])=>{refreshes++;successful=ids;}}/>);
  fireEvent.click(view.getByRole('button',{name:'移动'}));await waitFor(()=>assert.ok(view.getByRole('combobox',{name:'目标目录'})));
  assert.match(view.getByRole('combobox',{name:'目标目录'}).textContent||'',/他人目录/);
  fireEvent.click(view.getByRole('button',{name:'确认移动'}));
  await waitFor(()=>assert.match(view.getByRole('status').textContent||'',/文件不在当前分类或范围，未移动/));
  assert.equal(refreshes,1);assert.deepEqual(successful,['one']);assert.ok(requests.includes('move:one:null'));cleanup();

  view=render(<FileTable category="my_files" folderId={null} scope="user" selectedFileId={null} onSelectFile={()=>{}} refreshKey={0}/>);
  await waitFor(()=>assert.ok(view.getByTestId('library-file-row-one')));
  // 没有可勾选行时批量三颗按钮仍在（灰掉），删除不再被整体移除。
  assert.equal((view.getByRole('button',{name:'删除'}) as HTMLButtonElement).disabled,true);
  assert.equal((view.getByRole('button',{name:'移动'}) as HTMLButtonElement).disabled,true);
  assert.equal((view.getByRole('button',{name:'修改类型'}) as HTMLButtonElement).disabled,true);
  assert.equal(view.queryByRole('checkbox'),null);cleanup();

  missingMove='one';requests.length=0;
  view=table();await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));selectFiles(view);
  fireEvent.click(view.getByRole('button',{name:'移动'}));
  await waitFor(()=>assert.ok(view.getByRole('button',{name:'确认移动'})));
  fireEvent.click(view.getByRole('button',{name:'确认移动'}));
  await waitFor(()=>assert.match(view.getByRole('status').textContent||'',/成功 0 个，失败 2 个/));
  assert.match(view.getByRole('status').textContent||'',/合成附件.txt：文件不存在或你无权查看/);
  assert.match(view.getByRole('status').textContent||'',/合成指南.pdf：没有移动权限/);
  assert.deepEqual(requests.filter(r=>r.startsWith('move:')),['move:one:null','move:two:null']);cleanup();
  missingMove='';requests.length=0;
  view=table();await waitFor(()=>assert.ok(view.getByRole('checkbox',{name:'选择 合成附件.txt'})));
  selectFiles(view);fireEvent.click(view.getByRole('button',{name:'移动'}));
  await waitFor(()=>assert.ok(view.getByRole('combobox',{name:'目标目录'})));
  assert.ok(view.getByRole('option',{name:'不放进目录（未归类）'}));
  fireEvent.change(view.getByRole('combobox',{name:'目标目录'}),{target:{value:'parent'}});
  assert.equal((view.getByRole('button',{name:'确认移动'}) as HTMLButtonElement).disabled,true);
  assert.ok(view.getByText('所选文件已在目标目录，无需移动。'));assert.equal(requests.filter(r=>r.startsWith('move:')).length,0);cleanup();
  console.log('Batch move/delete DOM: move scenarios passed; batch delete entry restored after move and confirmed via dialog.');
}
void main().catch(e=>{console.error(e);process.exitCode=1;});

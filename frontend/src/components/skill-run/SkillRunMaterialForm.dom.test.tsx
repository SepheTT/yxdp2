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
let wrapperReady=false;
mock('next/navigation',{useRouter:()=>({push(){}})});
const api=require('@/lib/api');
mock('@/lib/api',{...api,getBatchCheckReadiness:async()=>({ready:wrapperReady,focus_field_key:'focus_scope'}),getLibraryFile:async(id:string)=>{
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
afterEach(()=>{cleanup();storage='available';reads=0;wrapperReady=false;});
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

test('填写框不用通用提示语：有示例显示在下方，旧技能默认的“一次就诊”显示为病历', () => {
  const config = c([{key:'encounter',label:'一次就诊',type:'encounter',required:true},
    {key:'extra',label:'补充用药',type:'text',example:'合成示例'}, {key:'note',label:'备注',type:'text',placeholder:'作者写的提示'}]);
  render(<Harness config={config}/>);
  assert.equal(document.querySelector('#extra')!.getAttribute('placeholder'), null);
  assert.equal(document.querySelector('#note')!.getAttribute('placeholder'), '作者写的提示');
  assert.ok(screen.getByText('示例：合成示例'));
  assert.equal(document.body.textContent?.includes('请输入本次要处理的内容'), false);
  assert.match(document.body.textContent || '', /还缺：病历/);
  assert.equal(document.body.textContent?.includes('一次就诊'), false);
});

test('只在批量包装可运行时显示显式多选动作', async () => {
  const config = c([{key:'encounter',label:'一次就诊',type:'encounter',required:true}]);
  const first = render(<Harness config={config}/>);
  await waitFor(() => assert.equal(screen.queryByRole('button',{name:'选择多份病历'}), null));
  first.unmount();
  wrapperReady = true;
  render(<Harness config={config}/>);
  await waitFor(() => assert.ok(screen.getByRole('button',{name:'选择多份病历'})));
});

test('表格材料从发布版读取列和必需性，下载保留顺序并安全转义表头', () => {
  const config = { ...c([{ key: 'file', label: '表格', type: 'file', required: true }]),
    table_batch_entry: { skill_id: 'batch', skill_version_id: 'published' }, table_columns: [
      { label: '必需列', required: true }, { label: '带"引号"', required: false }, { label: '=原样文本', required: false },
    ] };
  render(<Harness config={config} />);
  const template = screen.getByRole('link', { name: '下载空白表格模板' });
  const contents = decodeURIComponent(template.getAttribute('href')!.split(',').slice(1).join(','));
  assert.equal(contents.charCodeAt(0), 0xfeff);
  assert.ok(contents.startsWith(`\uFEFF"必需列","带""引号""","'=原样文本"`));
  assert.ok(screen.getByText(/必需列（必需）.*带"引号"（选填）/));
});

test('疑点不再显示固定示例，并说明文字会用于所有已选病历', async () => {
  const config = c([{key:'encounter',label:'病历',type:'encounter'}, {key:'focus_scope',label:'疑点原文',type:'textarea'}]);
  wrapperReady = true;
  const records = ['1', '2'].map(id => ({ encounter_id: id, version_id: 'v' + id,
    record: { encounter_id: id, uploaded_by: 'owner', identifier_summary: [], hospital: null, source: null,
      display_summary: null, encounter_time: null, created_at: '2026-01-01', revision: 1,
      latest_active_version_id: 'v' + id, default_readable_version_id: 'v' + id, default_run_ready: true, version_count: 1, active_version_count: 1,
      voided_version_count: 0, voided: false } }));
  render(<Harness config={config} initial={{recordsByField: {encounter: records}}} />);
  assert.equal(screen.queryByText(/示例：/), null);
  assert.ok(await screen.findByText(/这段疑点用于所有所选病历/));
});

test('串联流程的正式运行页按声明从资料库选主资料，并以同一文件启动', async () => {
  const { prepareSkillLaunch } = require('./skill-run-launch') as typeof import('./skill-run-launch');
  const config = { ...c([{ key: 'material', label: '主资料', type: 'file', required: true }]), workflow_format: 'general_workflow_v2',
    material_policy: { source: 'library', required: true, available: true, field: 'material', extensions: ['.pdf', '.txt'] } } as SkillRunConfigV2;
  const view = render(<Harness config={config} />);
  const picker = screen.getByRole('button', { name: '主资料 *' });
  assert.equal(picker.textContent, '选择或上传资料');
  assert.equal(document.querySelector('input[type="file"]'), null);
  view.unmount();
  const library = { fileId: 'lib-1', name: '已存.txt', status: 'readable' as const, source: 'library' as const, sizeBytes: 20, slotKey: 'material',
    metadata: { file_id: 'lib-1', original_name: '已存.txt', file_size_bytes: 20, lifecycle_status: 'active', storage_status: 'available', stored_file_exists: true } as never };
  assert.equal(validateSkillMaterials(config, { ...newSkillMaterialDraft(config), files: [library] }).ready, true);
  const launch = await prepareSkillLaunch(config, { ...newSkillMaterialDraft(config), files: [library] }, {
    readMaterialFile: async file => file, uploadCaseFiles: async () => { throw Error('no upload'); } });
  assert.equal(launch.kind, 'general');
  assert.deepEqual(launch.kind === 'general' && [launch.payload.general_input, launch.payload.input_files], [{ material: 'lib-1' }, ['lib-1']]);
});

test('逐段流程按起始字段从资料库选 PDF；旧版冻结图没有该字段时仍给出同一选择并以运行文件启动', async () => {
  const { prepareSkillLaunch } = require('./skill-run-launch') as typeof import('./skill-run-launch');
  const policy = { source: 'library', required: true, available: true, field: 'material_file', extensions: ['.pdf'] };
  const notes = { key: 'notes', label: '补充说明（可选）', type: 'text', required: false };
  const library = { fileId: 'pdf-1', name: '主资料.pdf', status: 'readable' as const, source: 'library' as const, sizeBytes: 20,
    metadata: { file_id: 'pdf-1', original_name: '主资料.pdf', file_size_bytes: 20, lifecycle_status: 'active', storage_status: 'available',
      stored_file_exists: true, doc_id: 'd', active_parse_run_id: 'p', active_retrieval_projection_id: 'r', is_searchable: true,
      index_status: 'success', parse_status: 'success', upload_status: 'success' } as never };
  for (const [name, fields, expected] of [
    ['新版', [notes, { key: 'material_file', label: '主资料', type: 'file', required: false }], { material_file: 'pdf-1' }],
    ['旧版', [notes], undefined],
  ] as const) {
    const config = { ...c([...fields]), workflow_format: 'general_workflow_v2', material_policy: policy } as SkillRunConfigV2;
    const view = render(<Harness config={config} />);
    assert.equal(screen.getByRole('button', { name: '主资料 *' }).textContent, '选择或上传资料', name);
    assert.equal(document.querySelector('input[type="file"]'), null, name);
    assert.match(document.body.textContent || '', /还缺：主资料/, name);
    view.unmount();
    const launch = await prepareSkillLaunch(config, { ...newSkillMaterialDraft(config), files: [library] }, {
      readMaterialFile: async file => file, uploadCaseFiles: async () => { throw Error('no upload'); } });
    assert.equal(launch.kind, 'general', name);
    assert.deepEqual(launch.kind === 'general' && [launch.payload.general_input, launch.payload.input_files], [expected, ['pdf-1']], name);
  }
});

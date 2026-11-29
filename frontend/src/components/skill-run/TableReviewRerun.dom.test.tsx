import assert from 'node:assert/strict';
import {afterEach, test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
import type {TableInspection, TableMapping} from './table-review-types';

const dom = new JSDOM('<!doctype html><html><body></body></html>', {url: 'http://localhost/'});
for (const key of ['window', 'document', 'navigator', 'HTMLElement', 'HTMLInputElement', 'Element', 'Node', 'MutationObserver', 'Event', 'File']) {
  Object.defineProperty(globalThis, key, {value: key === 'window' ? dom.window : (dom.window as any)[key], configurable: true});
}
Object.assign(globalThis, {React, IS_REACT_ACT_ENVIRONMENT: true});
function mock(path: string, exports: object) {const id = require.resolve(path); require.cache[id] = {id, filename: id, loaded: true, exports} as never;}
const original: TableMapping = {sheet: '原表', header_rows: [2, 3], data_start_row: 4,
  column_mapping: {序号: 'B', 名称: 'A', 数量: 'C'}, mapping_version: 'user-table-coordinates/v1',
  group_key_field: '序号', group_continuation: 'previous', supply_days_mapping: {quantity: '数量', raw_name: '名称'},
  tool_inputs: {lookup: {name: {extract_from: '名称'}}}};
const base: TableInspection = {file_name: '合成表.xlsx', sheets: ['默认表', '原表'],
  columns: [{column: 'A', label: '名称'}, {column: 'B', label: '序号'}, {column: 'C', label: '数量'}],
  fields: {序号: '序号', 名称: '名称', 数量: '数量'},
  mapping: {...original, sheet: '默认表', header_rows: [1], data_start_row: 2, group_key_field: null, group_continuation: undefined, supply_days_mapping: {}, tool_inputs: {}},
  group_suggestion: {column: 'B', value: 'SYN-1', rows: [4, 5], continuation: true},
  tool_inputs: [{tool: 'lookup', label: '名称资料', inputs: [{key: 'name', label: '名称', required: false}]}]};
let inspection = structuredClone(base);
let restored: TableMapping | null = original;
let restoreError = false;
let wrapper = false;
const reads: string[] = [];
const inspections: any[] = [];
const previews: any[] = [];
const starts: any[] = [];
const pushes: string[] = [];
const query = new URLSearchParams('skill_version_id=v1&file_id=file&from_run=prior');
const api = require('@/lib/api');
mock('@/lib/api', {...api,
  getSkillRunConfigV2: async () => ({skill_id: 'skill', skill_name: '合成技能', skill_scope: 'general', selected_version_id: 'v1', can_run: true,
    ...(wrapper ? {table_batch_entry: {skill_id: 'wrapper', skill_version_id: 'wv1'}} : {table_review_profile: 'user_table_review/v1'}), input_schema: {fields: []}}),
  getLibraryFile: async(id:string) => ({file_id:id,original_name:'synthetic.xlsx',file_size_bytes:10,lifecycle_status:'active',storage_status:'available',stored_file_exists:true}),
  getSkillRunsMaintenanceStatus: async () => null,
  reuseTableReviewMapping: async (id: string) => {reads.push(id); if (restoreError) throw Error('403'); return restored;},
  uploadCaseFiles: async () => ['new-file'],
  inspectTableReview: async (payload: any) => {inspections.push(payload); return inspection;},
  inspectCheckRunnerTrial: async () => inspection,
  previewTableReview: async (payload: any) => {previews.push(payload); return {counts: {objects: 60, rows: 167, missing_group_keys: 0}, ready: true, material_hash: 'synthetic-hash', samples: []};},
  startTableReview: async (payload: any) => {starts.push(payload); return {run_id: 'new-run'};},
});
mock('next/navigation', {useRouter: () => ({push: (url: string) => pushes.push(url)}), useSearchParams: () => query});
mock('next/link', {__esModule: true, default: ({href, children}: any) => <a href={href}>{children}</a>});
mock('@/lib/auth-context', {useAuth: () => ({user: {user_id: 'owner', role: 'member'}})});
mock('@/components/layout/header', {Header: () => null});
mock('@/components/layout/main', {Main: ({children}: any) => <main>{children}</main>});
const {render, fireEvent, screen, waitFor, cleanup} = require('@testing-library/react') as typeof import('@testing-library/react');
const Entry = require('../../app/skills/[skillId]/run/page').default;
const {UnifiedSkillRunPage} = require('./UnifiedSkillRunPage');
const {TableReviewPrepare} = require('./TableReviewPrepare');
afterEach(() => {cleanup(); inspection = structuredClone(base); restored = original; restoreError = false; wrapper = false; reads.length = 0; inspections.length = 0; previews.length = 0; starts.length = 0; pushes.length = 0;});

for (const shell of [false, true]) test(`rerun restores complete mapping through URL and requires preview/confirmation (wrapper=${shell})`, async () => {
  wrapper = shell;
  render(<Entry params={{skillId: 'skill'}}/>);
  await screen.findByText('已带入上次运行的设置，可直接预览，也可修改');
  assert.deepEqual(reads, ['prior']);
  assert.deepEqual(inspections[0], {skill_id: shell ? 'wrapper' : 'skill', skill_version_id: shell ? 'wv1' : 'v1', file_id: 'file', sheet: '原表'});
  for (const [label, value] of [['工作表', '原表'], ['表头行', '2,3'], ['数据起始行', '4'], ['用于合并的编号列', '序号'], ['列对应：序号', 'B'], ['计算列：数量', '数量'], ['计算列：名称', '名称']]) {
    assert.equal((screen.getByLabelText(label) as HTMLInputElement).value, value);
  }
  assert.equal((screen.getByLabelText('编号为空的行接在上一条有编号的材料后') as HTMLInputElement).checked, true);
  assert.equal(screen.queryByLabelText('之前的运行ID'), null);
  assert.equal(screen.queryByRole('button', {name: '复用列对应'}), null);
  assert.equal((screen.getByRole('button', {name: '开始运行'}) as HTMLButtonElement).disabled, true);
  fireEvent.click(screen.getByRole('button', {name: '预览审核对象'}));
  await screen.findByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'});
  assert.deepEqual(previews[0].mapping, original);
  assert.equal((screen.getByRole('button', {name: '开始运行'}) as HTMLButtonElement).disabled, true);
  fireEvent.click(screen.getByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'}));
  await waitFor(() => assert.equal((screen.getByRole('button', {name: '开始运行'}) as HTMLButtonElement).disabled, false));
  fireEvent.click(screen.getByRole('button', {name: '开始运行'}));
  await waitFor(() => assert.deepEqual(pushes, ['/skill-runs/new-run']));
  assert.deepEqual(starts[0].mapping, original);
  assert.equal(starts[0].file_id, 'file');
});

test('editing restored settings invalidates preview and confirmation without mutating the original', async () => {
  render(<Entry params={{skillId: 'skill'}}/>);
  await screen.findByText('已带入上次运行的设置，可直接预览，也可修改');
  fireEvent.click(screen.getByRole('button', {name: '预览审核对象'}));
  await screen.findByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'});
  fireEvent.click(screen.getByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'}));
  fireEvent.click(screen.getByLabelText('编号为空的行接在上一条有编号的材料后'));
  assert.equal((screen.getByLabelText('编号为空的行接在上一条有编号的材料后') as HTMLInputElement).checked, false);
  for (const [label, value] of [['用于合并的编号列', ''], ['计算列：数量', ''], ['列对应：名称', 'C'], ['表头行', '1'], ['数据起始行', '2'], ['名称资料 · 名称', '数量']]) {
    fireEvent.change(screen.getByLabelText(label), {target: {value}});
    assert.equal((screen.getByLabelText(label) as HTMLInputElement).value, value);
  }
  assert.equal(screen.queryByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'}), null);
  assert.equal(screen.queryByText('已带入上次运行的设置，可直接预览，也可修改'), null);
  assert.equal((screen.getByRole('button', {name: '开始运行'}) as HTMLButtonElement).disabled, true);
  fireEvent.click(screen.getByRole('button', {name: '预览审核对象'}));
  await screen.findByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'});
  assert.equal((screen.getByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'}) as HTMLInputElement).checked, false);
  assert.deepEqual(previews.at(-1).mapping, {...original, group_key_field: null, group_continuation: undefined,
    supply_days_mapping: {raw_name: '名称'}, column_mapping: {...original.column_mapping, 名称: 'C'}, header_rows: [1], data_start_row: 2,
    tool_inputs: {lookup: {name: '数量'}}});
  assert.equal(original.group_key_field, '序号');
  assert.equal(original.supply_days_mapping?.quantity, '数量');
});

for (const denied of [true, false]) test(`unavailable mapping falls back to editable defaults (denied=${denied})`, async () => {
  restoreError = denied; restored = null;
  render(<Entry params={{skillId: 'skill'}}/>);
  await screen.findByText(/未能带入上次运行的设置/);
  await screen.findByLabelText('用于合并的编号列');
  assert.equal(screen.queryByRole('alert'), null);
  assert.equal(inspections[0].file_id, 'file');
  assert.equal(inspections[0].sheet, undefined);
  assert.equal((screen.getByLabelText('用于合并的编号列') as HTMLSelectElement).value, '');
  fireEvent.click(screen.getByRole('button', {name: '按「序号」分组'}));
  fireEvent.click(screen.getByRole('button', {name: '预览审核对象'}));
  await screen.findByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'});
  assert.equal(previews[0].mapping.group_key_field, '序号');
});

for (const continuation of [false, true]) test(`first upload asks before applying suggested grouping and continuation=${continuation}`, async () => {
  inspection.group_suggestion!.continuation = continuation;
  render(<UnifiedSkillRunPage skillId="skill"/>);
  fireEvent.change(await screen.findByLabelText('上传审核表'), {target: {files: [new File(['synthetic'], 'synthetic.csv')]}});
  const suggestion = await screen.findByRole('button', {name:'按「序号」分组'});
  assert.equal((screen.getByLabelText('用于合并的编号列') as HTMLSelectElement).value, '');
  assert.deepEqual(reads, []);
  fireEvent.click(suggestion);
  assert.equal((screen.getByLabelText('用于合并的编号列') as HTMLSelectElement).value, '序号');
  assert.equal((screen.getByLabelText('编号为空的行接在上一条有编号的材料后') as HTMLInputElement).checked, continuation);
  fireEvent.change(screen.getByLabelText('用于合并的编号列'), {target: {value: ''}});
  assert.equal((screen.getByLabelText('用于合并的编号列') as HTMLSelectElement).value, '');
  assert.equal(screen.queryByText(/已按「序号」分组/), null);
});

test('no suggestion stays ungrouped; restored ungrouped mapping takes priority over suggestions', async () => {
  inspection.group_suggestion = null;
  const view = render(<TableReviewPrepare skillId="skill" versionId="v1"/>);
  fireEvent.change(screen.getByLabelText('上传审核表'), {target: {files: [new File(['synthetic'], 'synthetic.csv')]}});
  await screen.findByLabelText('用于合并的编号列');
  assert.equal((screen.getByLabelText('用于合并的编号列') as HTMLSelectElement).value, '');
  assert.equal(screen.queryByText(/已按/), null);
  view.unmount(); inspection = structuredClone(base);
  render(<TableReviewPrepare skillId="skill" versionId="v1" preselectedFileId="file" restoredMapping={inspection.mapping}/>);
  await screen.findByText('已带入上次运行的设置，可直接预览，也可修改');
  assert.equal((screen.getByLabelText('用于合并的编号列') as HTMLSelectElement).value, '');
});

test('trial proposes grouping and retains its confirmed mapping on restoration', async () => {
  const props = {skillId: 'skill', versionId: 'v1', preselectedFileId: 'file', trial: true};
  const view = render(<TableReviewPrepare {...props}/>);
  const suggestion = await screen.findByRole('button', {name:'按「序号」分组'});
  assert.equal((screen.getByLabelText('用于合并的编号列') as HTMLSelectElement).value, '');
  fireEvent.click(suggestion);
  assert.equal((screen.getByLabelText('用于合并的编号列') as HTMLSelectElement).value, '序号');
  view.unmount();
  render(<TableReviewPrepare {...props} restoredMapping={inspection.mapping}/>);
  await screen.findByText(/已沿用最近一次试做/);
  assert.equal((screen.getByLabelText('用于合并的编号列') as HTMLSelectElement).value, '');
});

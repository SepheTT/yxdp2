import assert from 'node:assert/strict';
import React from 'react';
import {JSDOM} from 'jsdom';
import type {TableInspection, TableMapping} from './table-review-types';
import {bindingOption, toolBindingsValid} from './table-tool-bindings';
import {runWarningPresentation} from '@/lib/run-warning-presentation';
const dom = new JSDOM('<!doctype html><html><body></body></html>', {url: 'http://localhost/'});
for (const [key, value] of Object.entries({window: dom.window, document: dom.window.document, navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement, Node: dom.window.Node, MutationObserver: dom.window.MutationObserver,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window)})) Object.defineProperty(globalThis, key, {value, configurable: true});
Object.assign(globalThis, {React, IS_REACT_ACT_ENVIRONMENT: true});
function mock(path: string, exports: object) {const id = require.resolve(path); require.cache[id] = {id, filename: id, loaded: true, exports} as never;}
const definitions = [{tool: 'parts', label: '零件资料', inputs: [{key: 'name', label: '名称', required: true}, {key: 'spec', label: '规格', required: false}]}];
const mapping: TableMapping = {sheet: 'CSV', header_rows: [1], data_start_row: 2, column_mapping: {清单: 'A', 规格列: 'B'}, mapping_version: 'user-table-coordinates/v1'};
const base: TableInspection = {sheets: ['CSV'], columns: [{column: 'A', label: '清单'}, {column: 'B', label: '规格列'}], fields: {清单: '清单', 规格列: '规格列'}, mapping, tool_inputs: definitions};
let inspection = structuredClone(base);
let prepared: {mapping: TableMapping} | null = null;
const previews: {mapping: TableMapping}[] = [];
const starts: {mapping: TableMapping}[] = [];
const api = require('@/lib/api');
mock('@/lib/api', {...api, inspectTableReview: async () => inspection, inspectCheckRunnerTrial: async () => inspection,
  startTableReview: async (value: {mapping: TableMapping}) => {starts.push(value); return {run_id: 'fake-run'};},
  previewTableReview: async (value: {mapping: TableMapping}) => {previews.push(value); return {counts: {objects: 1, rows: 1, missing_group_keys: 0}, ready: true, material_hash: 'hash', samples: []};}});
mock('next/navigation', {useRouter: () => ({push: () => {}})});
const {render, fireEvent, waitFor, cleanup} = require('@testing-library/react') as typeof import('@testing-library/react');
const {TableReviewPrepare} = require('./TableReviewPrepare');
const props = {generic: true, skillId: 'parts', versionId: 'v1', preselectedFileId: 'file', onPrepared: (value: {mapping: TableMapping} | null) => {prepared = value;}};

void (async () => {
  const view = render(<TableReviewPrepare {...props}/>);
  await waitFor(() => assert.ok(view.getByLabelText('零件资料 · 名称')));
  assert.ok(view.getAllByRole('option', {name: '从「清单」里识别（一格多个）'}).length);
  fireEvent.change(view.getByLabelText('零件资料 · 名称'), {target: {value: bindingOption({extract_from: '清单'})}});
  fireEvent.change(view.getByLabelText('零件资料 · 规格'), {target: {value: bindingOption({extract_from: '规格列'})}});
  assert.equal((view.getByRole('button', {name: '预览审核对象'}) as HTMLButtonElement).disabled, true);
  assert.match(view.getByRole('alert').textContent || '', /一次只能从同一列识别条目/);
  fireEvent.change(view.getByLabelText('零件资料 · 规格'), {target: {value: bindingOption({extract_from: '清单'})}});
  fireEvent.click(view.getByRole('button', {name: '预览审核对象'}));
  await waitFor(() => assert.ok(view.getByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'})));
  assert.deepEqual(previews.at(-1)?.mapping.tool_inputs, {parts: {name: {extract_from: '清单'}, spec: {extract_from: '清单'}}});
  fireEvent.click(view.getByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'}));
  fireEvent.click(view.getByRole('button', {name: '确认测试输入'}));
  await waitFor(() => assert.deepEqual(prepared?.mapping.tool_inputs, previews.at(-1)?.mapping.tool_inputs));
  const restoredMapping = previews.at(-1)!.mapping;
  cleanup();
  const restored = render(<TableReviewPrepare {...props} restoredMapping={restoredMapping}/>);
  await waitFor(() => assert.equal((restored.getByLabelText('零件资料 · 名称') as HTMLSelectElement).value, bindingOption({extract_from: '清单'})));
  cleanup();
  inspection = {...structuredClone(base), tool_bindings_default: {parts: {name: {extract_from: '清单'}, spec: '规格列'}}};
  const defaults = render(<TableReviewPrepare {...props}/>);
  await waitFor(() => assert.equal((defaults.getByLabelText('零件资料 · 名称') as HTMLSelectElement).value, bindingOption({extract_from: '清单'})));
  assert.equal((defaults.getByLabelText('零件资料 · 规格') as HTMLSelectElement).value, '规格列');
  cleanup();
  const run = render(<TableReviewPrepare {...props} onPrepared={undefined}/>);
  await waitFor(() => assert.equal((run.getByLabelText('零件资料 · 名称') as HTMLSelectElement).value, bindingOption({extract_from: '清单'})));
  fireEvent.click(run.getByRole('button', {name: '预览审核对象'}));
  await waitFor(() => assert.ok(run.getByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'})));
  fireEvent.click(run.getByRole('checkbox', {name:'我已核对列对应、合并方式和每份材料'}));
  fireEvent.click(run.getByRole('button', {name: '开始审核'}));
  await waitFor(() => assert.deepEqual(starts.at(-1)?.mapping.tool_inputs, {parts: {name: {extract_from: '清单'}, spec: '规格列'}}));
  cleanup();
  // Trial inspection supplies definitions asynchronously; defaults must use that fresh response.
  const trial = render(<TableReviewPrepare {...props} trial toolBindings={{parts: {name: {extract_from: '清单'}}}}/>);
  await waitFor(() => assert.equal((trial.getByLabelText('零件资料 · 名称') as HTMLSelectElement).value, bindingOption({extract_from: '清单'})));
  cleanup();
  assert.equal(toolBindingsValid({...mapping, tool_inputs: {parts: {name: {extract_from: '缺失'}}}}, definitions), false);
  assert.equal(toolBindingsValid({...mapping, tool_inputs: {parts: {unknown: '清单', name: '清单'}}}, definitions), false);
  assert.equal(toolBindingsValid({...mapping, tool_inputs: {parts: {name: '清单', spec: {extract_from: '清单'}}}}, definitions), true);
  assert.equal(runWarningPresentation('item_split_failed').message, '条目识别没完成，已按原行继续检查。');
  assert.equal(runWarningPresentation('item_split_empty').message, '没有识别出可核对的条目，已按原行继续检查。');
  console.log('Item split DOM: options, one-column guard, preview/save, restoration, defaults, trial prefill and validation passed');
})().catch(error => {console.error(error); process.exitCode = 1;});

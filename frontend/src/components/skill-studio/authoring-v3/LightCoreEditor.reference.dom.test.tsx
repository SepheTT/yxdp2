import assert from 'node:assert/strict';
import {afterEach, test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
import {blankCore, type CoreAnswer} from '@/lib/authoring-light';
import type {WorkspaceConfigurationProps} from './workspace-ui';

const dom = new JSDOM('<!doctype html><html><body></body></html>', {url: 'http://localhost/', pretendToBeVisual: true});
for (const key of ['window','document','navigator','HTMLElement','HTMLInputElement','Element','Node','NodeFilter','DocumentFragment','MutationObserver','Event','CustomEvent','MouseEvent'] as const)
  Object.defineProperty(globalThis, key, {value: dom.window[key], configurable: true});
Object.assign(globalThis, {React, IS_REACT_ACT_ENVIRONMENT: true, getComputedStyle: dom.window.getComputedStyle.bind(dom.window)});
const {render, screen, fireEvent, cleanup, waitFor, within} = require('@testing-library/react') as typeof import('@testing-library/react');
const {checkingWorkspaceUi: {Configuration}} = require('./checking-workspace-ui') as typeof import('./checking-workspace-ui');
afterEach(cleanup);

test('使用所选资料时可增删不同资料，并将两份资料保存为同一方面的标准', async () => {
  const references = [
    {file_id: 'doc-a', name: '资料甲', version: 'v1', version_label: '第一版', category: '参考资料'},
    {file_id: 'doc-b', name: '资料乙', version: 'v1', version_label: '第一版', category: '参考资料'},
  ];
  const question = (answer: CoreAnswer) => ({answer, confirmed: false, errors: []});
  const draft = {workspace: {adapter_view: {
    groups: [{title: '检查要求', questions: [
      question({...blankCore('C1'), key: 'C1', aspects: [{id: 'a', label: '方面甲'}]}),
      question(blankCore('C3')),
    ]}],
    references,
    file_ids: references.map(file => file.file_id),
  }}} as WorkspaceConfigurationProps['draft'];
  const requests: {name: string; payload?: Record<string, unknown>}[] = [];
  const action: WorkspaceConfigurationProps['action'] = async (name, payload) => {
    requests.push({name, payload});
    return null;
  };
  const noop = () => undefined;
  render(<Configuration draft={draft} action={action} setShape={noop} onMaterial={noop}
    shape={undefined} material={undefined} disabled={false} locked={false}/>);

  fireEvent.click(screen.getByLabelText('使用所选资料'));
  const first = screen.getByLabelText('选择资料');
  fireEvent.change(first, {target: {value: 'doc-a'}});
  const summary = first.closest('details')?.querySelector('summary');
  assert.ok(summary);
  fireEvent.click(summary);
  assert.ok(screen.getByText('可以选多份资料，都作为这一方面的标准；有特别要求时再补充。'));
  const add = screen.getByRole('button', {name: '再用一份资料'});
  assert.equal(screen.queryByRole('button', {name: '删除资料 1'}), null);
  fireEvent.click(add);
  const second = screen.getByLabelText('另一份资料');
  assert.equal(within(second).queryByRole('option', {name: '资料甲（第一版）'}), null);
  assert.ok(within(first).getByRole('option', {name: '资料甲（第一版）'}));
  await waitFor(() => assert.equal(document.activeElement?.id, second.id));

  fireEvent.change(second, {target: {value: 'doc-b'}});
  assert.equal(within(first).queryByRole('option', {name: '资料乙（第一版）'}), null);
  fireEvent.click(screen.getByRole('button', {name: '删除资料 2'}));
  assert.equal(screen.queryByLabelText('另一份资料'), null);
  assert.ok(within(first).getByRole('option', {name: '资料乙（第一版）'}));
  fireEvent.click(add);
  fireEvent.change(screen.getByLabelText('另一份资料'), {target: {value: 'doc-b'}});

  assert.equal(screen.queryByLabelText('各自怎么用？'), null);
  fireEvent.click(screen.getByRole('button', {name: '保存核对要求'}));
  await waitFor(() => {
    assert.equal(requests.length, 1);
    assert.equal(requests[0].name, 'save_requirements');
    const standard = (requests[0].payload?.answers as CoreAnswer[]).find(answer => answer.key === 'C3')?.standards[0];
    assert.deepEqual(standard, {aspect_id: 'a', mode: 'reference', parts: [], file_ids: ['doc-a', 'doc-b'], method: '', note: ''});
  });
});

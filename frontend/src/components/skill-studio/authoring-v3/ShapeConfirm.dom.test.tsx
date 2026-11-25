import assert from 'node:assert/strict';
import { test, afterEach } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/' });
for (const key of ['window', 'document', 'navigator', 'HTMLElement', 'HTMLInputElement', 'HTMLTextAreaElement', 'Element', 'Node', 'MutationObserver', 'Event', 'MouseEvent'] as const)
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
const shape = { version: 1, kind: 'row', conclusion: { label: '结论', options: ['通过'] }, fields: [], sections: [], show: 'all' };
const { ApiRequestError } = require('@/lib/api') as typeof import('@/lib/api');
const proposalErrors: InstanceType<typeof ApiRequestError>[] = [];
const apiId = require.resolve('@/lib/api');
require.cache[apiId] = { id: apiId, filename: apiId, loaded: true, exports: {
  ApiRequestError,
  proposeAuthoringShape: async () => {
    const error = proposalErrors.shift();
    if (error) throw error;
    return { status: 'done', shape, batch_report_requirement: '按科室统计', suggestions: [], notes: [] };
  },
} } as any;
const { ShapeConfirm } = require('./ShapeConfirm');
const { render, screen, cleanup, fireEvent } = require('@testing-library/react');
afterEach(() => { cleanup(); proposalErrors.length = 0; });
const label = '批量跑完后的汇总报告要求（可不填，不填就出默认汇总）';
const base = { formDraftId: 'd', revision: 0, dirty: false, disabled: false, confirmed: false, document: false,
  onSave: async () => undefined, onConfirmed: () => {} };

test('D22 invalid shape proposal shows the existing retry message and can be retried', async () => {
  proposalErrors.push(new ApiRequestError(422, 'shape_proposal_invalid'));
  render(<ShapeConfirm {...base} />);
  assert.equal((await screen.findByRole('alert')).textContent, '这次没排出来，可以重试，也可以自己加项。');
  assert.equal(screen.queryByText(/shape_proposal_invalid/), null);
  fireEvent.click(screen.getByRole('button', { name: '按描述排结果样子' }));
  assert.ok(await screen.findByLabelText('结论叫什么'));
  assert.equal(screen.queryByRole('alert'), null);
});

test('D22 shape proposal keeps distinct permission, revision, and missing-file guidance', async () => {
  const cases = [
    [403, 'shape_proposal_invalid', '你目前没有执行这项操作的权限。原文仍保留在本页。'],
    [409, 'form_revision_conflict', '原流程的保存内容已变化，不能自动回填。新能力仍保留，请回原流程核对。'],
    [422, 'form_asset_unavailable', '无法读取随附文件，请检查文件是否仍可用。'],
  ] as const;
  for (const [status, code, message] of cases) {
    proposalErrors.push(new ApiRequestError(status, code));
    const view = render(<ShapeConfirm {...base} />);
    assert.equal((await screen.findByRole('alert')).textContent, message);
    view.unmount();
  }
});

test('assistant drafts the optional batch requirement, and the author can edit it', async () => {
  const values: string[] = [];
  render(<ShapeConfirm {...base} batchCapable reportRequirement="" onReportRequirement={(v: string) => values.push(v)} />);
  await screen.findByLabelText('结论叫什么');
  assert.deepEqual(values, ['按科室统计']);
  fireEvent.change(screen.getByLabelText(label), { target: { value: '按状态统计' } });
  assert.deepEqual(values, ['按科室统计', '按状态统计']);
});
test('single material and document shapes have no batch requirement field', () => {
  render(<ShapeConfirm {...base} document saved={shape} />);
  assert.equal(screen.queryByLabelText(label), null);
});


test("the example uses one pending scenario and an explicit not-applicable option", () => {
  const saved = {...shape, show: "problems_only", fields: [
    { key: "why", label: "原因", type: "text", options: [], multi: false },
    { key: "fix", label: "修改建议", type: "text", options: [], multi: false },
  ]};
  render(<ShapeConfirm {...base} saved={saved} proposal={{ examples: { why: "作者要求，模型推理" } }} />);
  assert.equal(screen.queryByText(/模型推理/), null);
  assert.ok(screen.getByText("缺少本项所需资料，请核对原文"));
  assert.ok(screen.getByText("补齐本项所需资料后再核对"));
  fireEvent.click(screen.getByRole("button", { name: "加入不适用" }));
  assert.ok(screen.getByRole("button", { name: "去掉选项 不适用" }));
  assert.equal(screen.queryByRole("button", { name: "加入不适用" }), null);
});

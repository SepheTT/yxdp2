import assert from 'node:assert/strict';
import { test, afterEach } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/' });
for (const key of ['window', 'document', 'navigator', 'HTMLElement', 'HTMLInputElement', 'HTMLTextAreaElement', 'Element', 'Node', 'MutationObserver', 'Event', 'MouseEvent'] as const)
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
const shape = { version: 1, kind: 'row', conclusion: { label: '结论', options: ['通过'] }, fields: [], sections: [], show: 'all' };
const apiId = require.resolve('@/lib/api');
require.cache[apiId] = { id: apiId, filename: apiId, loaded: true, exports: {
  proposeAuthoringShape: async () => ({ status: 'done', shape, batch_report_requirement: '按科室统计', suggestions: [], notes: [] }),
} } as any;
const { ShapeConfirm } = require('./ShapeConfirm');
const { render, screen, cleanup, fireEvent } = require('@testing-library/react');
afterEach(cleanup);
const label = '批量跑完后的汇总报告要求（可不填，不填就出默认汇总）';
const base = { formDraftId: 'd', revision: 0, dirty: false, disabled: false, confirmed: false, document: false,
  onSave: async () => undefined, onConfirmed: () => {} };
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

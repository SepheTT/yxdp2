import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/' });
for (const [key, value] of Object.entries({ window: dom.window, document: dom.window.document, navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement, Node: dom.window.Node, MutationObserver: dom.window.MutationObserver })) Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "localStorage", { value: { getItem: () => null }, configurable: true });
const { render, fireEvent, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
const { EvidenceFloorPanel } = require('./EvidenceFloorPanel');
const { RunResultRenderer } = require('./RunResultRenderer');
const value = { schema_version: 'evidence_floor/v1', findings: [{ conclusion: '剂量不合理', verdict: '需人工',
  gap_reasons: ['source_text_required'], basis: [
    { kind: 'record', row: 2, column_name: '剂量', value: '80mg', quote: '80mg' },
    { kind: 'kb', document_name: '通用标准', page_no: 3, quote: '真实返回资料原文', source_ref: 'ref' },
  ],
}] };
const view = render(<EvidenceFloorPanel value={value} />);
assert.match(view.container.textContent || '', /必须有资料原文/);
assert.match(view.container.textContent || '', /资料原文 · 通用标准 第3页/);
assert.match(view.container.textContent || '', /原表第 2 行 · 剂量/);
const review = view.getByText('查看待核内容').closest('details')!;
assert.equal(review.open, false);
fireEvent.click(view.getByText('查看待核内容')); assert.equal(review.open, true);
const disclosure = view.getByText('展开依据（2）');
const details = disclosure.closest('details')!;
assert.equal(details.open, false);
fireEvent.click(disclosure); assert.equal(details.open, true);
assert.ok(view.getByText('第 1 处 · 待核'));
assert.match(details.textContent || '', /80mg/); assert.match(details.textContent || '', /真实返回资料原文/);
cleanup();
const result = render(<RunResultRenderer detail={{ run_id: 'run', runner_scope: 'general', status: 'success',
  analysis_result: { output: '已标为需人工', evidence_floor: value }, warnings: [] } as never} />);
assert.ok(result.getByLabelText('需人工核实')); assert.match(result.container.textContent || '', /真实返回资料原文/);
cleanup(); console.log('Evidence result DOM: saved run wiring, separate sources, expand and manual reason passed');

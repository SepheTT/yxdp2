import assert from 'node:assert/strict';
import { test, afterEach } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/' });
for (const key of ['window', 'document', 'navigator', 'HTMLElement', 'Element', 'Node', 'MutationObserver', 'Event', 'MouseEvent'] as const)
  Object.defineProperty(globalThis, key, { value: dom.window[key], configurable: true });
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
let state: any = { status: 'waiting', can_generate: false };
let requested = 0; let downloads: any[] = []; let details = 0;
let tick: (() => void) | undefined;
window.setInterval = ((cb: () => void) => { tick = cb; return 1; }) as any;
window.clearInterval = () => { tick = undefined; };
const apiId = require.resolve("@/lib/api");
require.cache[apiId] = { id: apiId, filename: apiId, loaded: true, exports: {
  getBatchReport: async () => ({ parent_run_id: 'r', ...state }),
  regenerateBatchReport: async () => { requested++; return { parent_run_id: 'r', status: 'pending', can_generate: true }; },
  downloadChatArtifact: async (...args: any[]) => { downloads.push(args); },
} } as any;
const { BatchReportCard } = require('./BatchReportCard');
const { render, cleanup, screen, fireEvent, waitFor } = require('@testing-library/react');
afterEach(() => { cleanup(); requested = 0; downloads = []; details = 0; tick = undefined; });
test('pending/running poll to done; both downloads refer to the saved snapshot', async () => {
  state = { status: 'pending', can_generate: true };
  render(<BatchReportCard runId="r" onDownloadDetails={async () => { details++; }} />);
  await screen.findByText('生成中，完成后可下载。');
  assert.equal((screen.getByRole('button', { name: '重新生成汇总报告' }) as HTMLButtonElement).disabled, true);
  state = { status: 'done', can_generate: true, row_count: 2, docx_path: 'exports/batch-a.docx', xlsx_path: 'exports/batch-b.xlsx' };
  await React.act(async () => { tick?.(); });
  await screen.findByRole('button', { name: '下载汇总 Word' });
  fireEvent.click(screen.getByRole('button', { name: '下载汇总 Word' }));
  await waitFor(() => assert.equal(downloads.length, 1));
  fireEvent.click(screen.getByRole('button', { name: '导出全部明细 Excel' }));
  await waitFor(() => assert.equal(downloads.length, 2));
  assert.deepEqual(downloads.map(d => d[1]), ['exports/batch-a.docx', 'exports/batch-b.xlsx']); assert.equal(details, 0);
});
test('failed says why, and repeated clicks while pending do not regenerate', async () => {
  state = { status: 'failed', reason: '生成中断', can_generate: true };
  render(<BatchReportCard runId="r" />); await screen.findByText('生成中断');
  fireEvent.click(screen.getByRole('button', { name: '重新生成汇总报告' }));
  await screen.findByText('生成中，完成后可下载。');
  fireEvent.click(screen.getByRole('button', { name: '重新生成汇总报告' }));
  assert.equal(requested, 1);
});
test('read-only and old versions have no generation button; live detail fallback remains available', async () => {
  state = { status: 'not_supported', can_generate: false };
  render(<BatchReportCard runId="r" onDownloadDetails={async () => { details++; }} />);
  await screen.findByText('此版本不支持汇总报告');
  assert.equal(screen.queryByRole('button', { name: '重新生成汇总报告' }), null);
  fireEvent.click(screen.getByRole('button', { name: '导出全部明细 Excel' }));
  await waitFor(() => assert.equal(details, 1));
});

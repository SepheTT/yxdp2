import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
import { afterEach, test } from 'node:test';
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://127.0.0.1/' });
for (const key of ['window', 'document', 'navigator', 'HTMLElement', 'HTMLInputElement', 'Element', 'Node', 'MutationObserver', 'Event']) Object.defineProperty(globalThis, key, { value: key === 'window' ? dom.window : (dom.window as any)[key], configurable: true });
Object.assign(globalThis, { React, self: dom.window, IS_REACT_ACT_ENVIRONMENT: true });
function mock(path: string, exports: object) { const id = require.resolve(path); require.cache[id] = { id, filename: id, loaded: true, exports } as never; }
const calls: any[] = [], pushes: string[] = [];
let failure = true, wrapperVersion = 'wrapper-v1';
const encounters = [{ encounter_id: 'e1', version_id: 'v1', runReady: true }, { encounter_id: 'e2', version_id: 'v2', runReady: true }];
mock('@/lib/api', {
  ...require('@/lib/api'),
  getSkillRunConfigV2: async () => ({ input_schema: { fields: [{ key: 'choice', type: 'text', label: '合成选项', decision_input: 'choice' }] } }),
  getBatchCheckReadiness: async () => ({ ready: true, wrapper_version_id: wrapperVersion }),
  refreshPatientRecordBeforeRun: async (id: string) => { calls.push({ refresh: id }); return { status: 'not_needed', version_id: id }; },
  createBatchCheck: async (payload: unknown) => { calls.push(payload); if (failure) throw Error('合成网关超时'); return { run_id: 'trial-parent' }; },
});
mock('@/lib/auth-context', { useAuth: () => ({ user: { role: 'admin' } }) });
mock('next/navigation', { useRouter: () => ({ push: (href: string) => pushes.push(href) }) });
mock('@/components/skill-run/RecordPicker', {
  RecordSelectionSummary: ({ onEdit }: any) => <button onClick={onEdit}>选择合成病历</button>,
  RecordPicker: ({ open, onConfirm, onOpenChange }: any) => open ? <button onClick={() => { onConfirm(encounters); onOpenChange(false); }}>确认合成病历</button> : null,
});
const { render, fireEvent, screen, waitFor, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
const { RecordBatchTrialPanel } = require('./RecordBatchTrialPanel');
afterEach(() => { cleanup(); calls.length = 0; pushes.length = 0; failure = true; wrapperVersion = 'wrapper-v1'; });
async function openTrial() {
  render(<RecordBatchTrialPanel childHref="/skills/child/run?skill_version_id=child-v1" wrapperVersionId="wrapper-v1" />);
  fireEvent.click(screen.getByRole('button', { name: '管理员试跑病历批量流程' }));
  await screen.findByLabelText('合成选项');
  fireEvent.click(screen.getByRole('button', { name: '选择合成病历' }));
  fireEvent.click(screen.getByRole('button', { name: '确认合成病历' }));
}
test('admin batch trial queues without HIS refresh, reuses failed attempt key, changes key for edits and new attempts', async () => {
  await openTrial();
  const button = () => screen.getByRole('button', { name: '开始试跑' }) as HTMLButtonElement;
  fireEvent.click(button()); await screen.findByText('合成网关超时');
  assert.equal(calls.length, 1, 'submission must not refresh each record before POST');
  const first = calls[0];
  assert.match(first.client_request_id, /^[0-9a-f]{8}-[0-9a-f]{4}-4[0-9a-f]{3}-[89ab][0-9a-f]{3}-[0-9a-f]{12}$/);
  assert.deepEqual(first.encounters, [{ encounter_id: 'e1', version_id: 'v1' }, { encounter_id: 'e2', version_id: 'v2' }]);
  assert.equal(first.trial, true);
  fireEvent.click(button()); await waitFor(() => assert.equal(calls.length, 2)); await waitFor(() => assert.equal(button().disabled, false));
  assert.equal(calls[1].client_request_id, first.client_request_id);
  fireEvent.change(screen.getByLabelText('合成选项'), { target: { value: '修改内容' } });
  fireEvent.click(button()); await waitFor(() => assert.equal(calls.length, 3)); await waitFor(() => assert.equal(button().disabled, false));
  assert.notEqual(calls[2].client_request_id, first.client_request_id); assert.deepEqual(calls[2].general_input, { choice: '修改内容' });
  failure = false; fireEvent.click(button()); await waitFor(() => assert.deepEqual(pushes, ['/skill-runs/trial-parent']));
  assert.equal(calls[3].client_request_id, calls[2].client_request_id);
  await waitFor(() => assert.equal(button().disabled, false)); fireEvent.click(button()); await waitFor(() => assert.equal(calls.length, 5));
  assert.notEqual(calls[4].client_request_id, calls[3].client_request_id);
});
test('admin trial still blocks if the server wrapper version changes', async () => {
  wrapperVersion = 'other-wrapper'; await openTrial();
  fireEvent.click(screen.getByRole('button', { name: '开始试跑' }));
  await screen.findByText('当前可试跑版本已变化，请打开最新的病历批量草稿。');
  assert.equal(calls.length, 0);
});

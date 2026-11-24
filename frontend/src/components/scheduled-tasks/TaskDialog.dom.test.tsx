import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';

const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://127.0.0.1/' });
for (const key of ['window', 'document', 'navigator', 'HTMLElement', 'HTMLInputElement', 'Element', 'Node', 'NodeFilter', 'DocumentFragment', 'MutationObserver', 'Event', 'CustomEvent']) {
  Object.defineProperty(globalThis, key, { value: key === 'window' ? dom.window : (dom.window as any)[key], configurable: true });
}
Object.assign(globalThis, { React, self: dom.window, IS_REACT_ACT_ENVIRONMENT: true,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  requestAnimationFrame: (fn: FrameRequestCallback) => setTimeout(() => fn(0), 0), cancelAnimationFrame: clearTimeout });
function mock(path: string, exports: object) {
  const id = require.resolve(path); require.cache[id] = { id, filename: id, loaded: true, exports } as never;
}
const created: Record<string, unknown>[] = [];
mock('@/lib/auth-context', { useAuth: () => ({ user: { role: 'member', user_id: 'synthetic-member' } }) });
mock('@/lib/api', { ...require('@/lib/api'),
  listSelectableScheduledSkills: async () => [{ skill_id: 'synthetic', skill_name: '合成技能' }],
  previewCron: async () => ({ next_runs: [] }),
  createScheduledTask: async (payload: Record<string, unknown>) => { created.push(payload); return { task_id: 'synthetic' }; } });
const { render, fireEvent, waitFor, cleanup } = require('@testing-library/react');
const { TaskDialog } = require('./TaskDialog');

void (async () => {
  const skill = { skill_id: 'synthetic', skill_name: '合成技能', skill_version_id: 'exact-1',
    requires_input_text: false, supports_sandbox_settings: false };
  const view = render(<TaskDialog open task={null} handoff={skill}
    catalog={{ status: 'ready', items: [], retry() {} }} onOpenChange={() => {}} onSuccess={() => {}} />);
  fireEvent.click(view.getByRole('radio', { name: '按日历重复' }));
  assert.ok(view.getByText(/例如：每天早上 8 点执行/));
  assert.doesNotMatch(view.container.textContent || '', /Cron/);
  assert.ok(view.getByText(/只需填写文字即可运行/));
  assert.ok(view.getByText(/发到你的「定时任务通知」对话/));
  await waitFor(() => assert.equal((view.getByRole('button', { name: '创建任务' }) as HTMLButtonElement).disabled, false));
  fireEvent.change(view.getByPlaceholderText('例如：药事制度重点提示'), { target: { value: '合成一次性任务' } });
  fireEvent.click(view.getByRole('radio', { name: '只执行一次' }));
  assert.match(view.getByText(/执行结束后自动完成/).textContent || '', /错过指定时间不补跑/);
  fireEvent.change(view.getByLabelText('执行日期和时间（北京时间）'), { target: { value: '2020-01-01T08:00' } });
  fireEvent.click(view.getByRole('button', { name: '创建任务' }));
  assert.equal(created.length, 0);
  assert.ok(view.getByText('请选择晚于当前时间的执行日期和时间'));
  fireEvent.change(view.getByLabelText('执行日期和时间（北京时间）'), { target: { value: '2099-01-01T08:00' } });
  fireEvent.click(view.getByRole('button', { name: '创建任务' }));
  await waitFor(() => assert.equal(created.length, 1));
  assert.equal(created[0].skill_version_id, 'exact-1');
  assert.equal(created[0].trigger_type, 'run_at');
  assert.equal(created[0].run_at, '2099-01-01T00:00:00.000Z');
  assert.equal(created[0].cron_expression, undefined);
  assert.equal(created[0].interval_seconds, undefined);
  cleanup();
  console.log('One-shot dialog: option, Beijing date, past guard and create payload passed');
})().catch(error => { console.error(error); process.exitCode = 1; });

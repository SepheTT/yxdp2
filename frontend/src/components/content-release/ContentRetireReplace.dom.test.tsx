import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import { JSDOM } from "jsdom";
import React from "react";
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost' });
for (const [key, value] of Object.entries({ window: dom.window, self: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Node: dom.window.Node,
  NodeFilter: dom.window.NodeFilter, DocumentFragment: dom.window.DocumentFragment,
  MutationObserver: dom.window.MutationObserver, Event: dom.window.Event, CustomEvent: dom.window.CustomEvent,
  localStorage: dom.window.localStorage, getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  requestAnimationFrame: (cb: any) => dom.window.setTimeout(cb, 0), cancelAnimationFrame: (id: number) => dom.window.clearTimeout(id),
  React, IS_REACT_ACT_ENVIRONMENT: true })) Object.defineProperty(globalThis, key, { value, configurable: true, writable: true });
function mock(path: string, exports: object) { const id = require.resolve(path); require.cache[id] = { id, filename: id, loaded: true, exports } as never; }
mock('next/navigation', { useRouter: () => ({ push() {} }) });
mock('@/components/layout/header', { Header: () => null });
mock('@/components/layout/main', { Main: ({ children }: any) => <main>{children}</main> });
mock('sonner', { toast: { success() {}, error() {} } });
let installed = false; let blocked = false; let legacy = false;
let missingRemovals = false; let submitFailure: Error | null = null; let referenceBlocked = false;
let activationStep = 5; let reusedKnowledge = false;
let decisions: any = {}; const calls: any[] = [];
function deployment() { return {
  deployment_id: 'dep', release_id: 'release', target_environment_key: 'target',
  status: installed ? 'ready_to_activate' : 'preflight_passed', ui_step: installed ? activationStep : 2,
  allowed_actions: [installed ? 'activate' : 'install'], blockers: [], maintenance: {},
  items: [{ asset_key: 'skill:new', asset_type: 'skill', family: 'general_skill', status: 'validated', target_refs: {}, proof_refs: {} },
    { asset_key: 'skill:flow', asset_type: 'workflow', family: 'general_workflow_v2', status: 'validated', target_refs: {}, proof_refs: {} }],
  removals: missingRemovals ? undefined : legacy ? [] : [{ asset_key: 'skill:old', asset_type: 'skill', label: '旧能力', blockers: blocked ? [{ code: 'in_use', detail: '仍被其他能力使用' }] : referenceBlocked ? [{ code: 'managed_asset_in_use_by_unmanaged_consumer', detail: '仍被原有流程使用', consumer_skill_ids: ['old-flow'] }] : [] },
    { asset_key: 'kb:old', asset_type: 'knowledge', label: '旧资料', retain_by_default: reusedKnowledge, blockers: [] }],
  replacement_candidates: [{ skill_id: 'old', label: '原有能力', asset_type: 'skill', status: 'published' },
    { skill_id: 'old-flow', label: '原有流程', asset_type: 'workflow', status: 'draft' }],
  target_decisions: decisions,
}; }
mock('@/lib/api', {
  getContentReleaseCandidates: async () => ({ groups: [] }),
  getContentDeployment: async () => deployment(),
  preflightContentDeployment: async () => { calls.push(['preflight']); missingRemovals = false; decisions = { ...decisions, confirmed_removals: [] }; return deployment(); },
  installContentDeployment: async (id: string, payload: any) => { calls.push(['install', id, payload]); if (submitFailure) throw submitFailure; decisions = payload; installed = true; return deployment(); },
  activateContentDeployment: async (id: string, payload: any) => { calls.push(['activate', id, payload]); if (submitFailure) throw submitFailure; return { ...deployment(), status: 'activated', ui_step: 5, allowed_actions: ['download_receipt'] }; },
});
const { render, fireEvent, waitFor, cleanup } = require('@testing-library/react');
const Page = require('@/app/(admin)/skill-assets/page').default;
afterEach(() => { cleanup(); localStorage.clear(); installed = blocked = legacy = missingRemovals = referenceBlocked = reusedKnowledge = false; submitFailure = null; activationStep = 5; decisions = {}; calls.length = 0; });
async function load() {
  localStorage.setItem('yxdp2:last-content-deployment', 'dep');
  const v = render(<Page />); await waitFor(() => assert.ok(v.getByRole('button', { name: '回到当前第 2 步' })));
  fireEvent.click(v.getByRole('button', { name: '回到当前第 2 步' }));
  await waitFor(() => assert.ok(v.getByRole('button', { name: '安装到暂存区' }))); return v;
}
test('all retirements must be checked; same-type selection reaches install and activation', async () => {
  const v = await load(); const install = v.getByRole('button', { name: '安装到暂存区' });
  fireEvent.click(v.getByRole('checkbox', { name: /已确认维护窗口/ }));
  assert.equal(install.disabled, true);
  fireEvent.click(v.getByRole('checkbox', { name: '确认下线 旧能力' })); assert.equal(install.disabled, true);
  fireEvent.click(v.getByRole('checkbox', { name: '确认下线 旧资料' })); assert.equal(install.disabled, false);
  const select = v.getByRole('combobox', { name: 'skill:new 取代' }); assert.equal(select.value, '');
  assert.equal(Array.from(select.options).some((o: any) => o.value === 'old-flow'), false);
  fireEvent.change(select, { target: { value: 'old' } });
  fireEvent.click(install);
  await waitFor(() => assert.ok(v.getByRole('button', { name: '正式启用' })));
  assert.deepEqual(calls[0], ['install', 'dep', { confirmed_removals: ['skill:old', 'kb:old'], retained_removals: [], replacements: { 'skill:new': 'old' } }]);
  fireEvent.click(v.getByRole('button', { name: '正式启用' }));
  await waitFor(() => assert.equal(calls.length, 2)); assert.deepEqual(calls[1], ['activate', 'dep', calls[0][2]]);
});
test('retention is knowledge-only, mutually exclusive, and reaches install and activation', async () => {
  const v = await load();
  assert.equal(v.queryByRole('checkbox', { name: '保留资料 旧能力' }), null);
  fireEvent.click(v.getByRole('checkbox', { name: /已确认维护窗口/ }));
  fireEvent.click(v.getByRole('checkbox', { name: '确认下线 旧能力' }));
  fireEvent.click(v.getByRole('checkbox', { name: '确认下线 旧资料' }));
  fireEvent.click(v.getByRole('checkbox', { name: '保留资料 旧资料' }));
  assert.equal(v.getByRole('checkbox', { name: '确认下线 旧资料' }).getAttribute('aria-checked'), 'false');
  fireEvent.click(v.getByRole('checkbox', { name: '确认下线 旧资料' }));
  assert.equal(v.getByRole('checkbox', { name: '保留资料 旧资料' }).getAttribute('aria-checked'), 'false');
  fireEvent.click(v.getByRole('checkbox', { name: '保留资料 旧资料' }));
  fireEvent.click(v.getByRole('button', { name: '安装到暂存区' }));
  await waitFor(() => assert.ok(v.getByRole('button', { name: '正式启用' })));
  assert.deepEqual(calls[0][2], { confirmed_removals: ['skill:old'], retained_removals: ['kb:old'], replacements: {} });
  assert.equal(v.getByRole('checkbox', { name: '保留资料 旧资料' }).getAttribute('aria-checked'), 'true');
  fireEvent.click(v.getByRole('button', { name: '正式启用' }));
  await waitFor(() => assert.equal(calls.length, 2));
  assert.deepEqual(calls[1][2], calls[0][2]);
});
test('reused knowledge is retained automatically and needs no removal confirmation', async () => {
  reusedKnowledge = true;
  const v = await load();
  const retain = v.getByRole('checkbox', { name: '保留资料 旧资料' });
  assert.equal(retain.getAttribute('aria-checked'), 'true'); assert.equal(retain.disabled, true);
  assert.equal(v.getByRole('checkbox', { name: '确认下线 旧资料' }).disabled, true);
  fireEvent.click(v.getByRole('checkbox', { name: /已确认维护窗口/ }));
  fireEvent.click(v.getByRole('checkbox', { name: '确认下线 旧能力' }));
  assert.equal(v.getByRole('button', { name: '安装到暂存区' }).disabled, false);
});
test('blockers stay visible and cannot be checked away', async () => {
  blocked = true; const v = await load();
  assert.ok(v.getByText('仍被其他能力使用'));
  assert.equal(v.getByRole('checkbox', { name: '确认下线 旧能力' }).disabled, true);
  assert.equal(v.getByRole('button', { name: '安装到暂存区' }).disabled, true);
});
test('unchecking a retirement blocks installation again', async () => {
  const v = await load();
  for (const name of [/已确认维护窗口/, '确认下线 旧能力', '确认下线 旧资料']) fireEvent.click(v.getByRole('checkbox', { name }));
  assert.equal(v.getByRole('button', { name: '安装到暂存区' }).disabled, false);
  fireEvent.click(v.getByRole('checkbox', { name: '确认下线 旧能力' }));
  assert.equal(v.getByRole('button', { name: '安装到暂存区' }).disabled, true);
});
test('no retirements and default no replacement keep the original maintenance gate', async () => {
  legacy = true; const v = await load();
  assert.equal(v.queryByText('将下线的在管能力和资料'), null);
  fireEvent.click(v.getByRole('checkbox', { name: /已确认维护窗口/ }));
  fireEvent.click(v.getByRole('button', { name: '安装到暂存区' }));
  await waitFor(() => assert.equal(calls.length, 1));
  assert.deepEqual(calls[0][2], { confirmed_removals: [], retained_removals: [], replacements: {} });
});
test('saved target decisions survive reload and activation submits the saved choice', async () => {
  installed = true; decisions = { confirmed_removals: ['skill:old', 'kb:old'], replacements: { 'skill:flow': 'old-flow' } };
  localStorage.setItem('yxdp2:last-content-deployment', 'dep'); const v = render(<Page />);
  await waitFor(() => assert.ok(v.getByRole('button', { name: '回到当前第 5 步' })));
  fireEvent.click(v.getByRole('button', { name: '回到当前第 5 步' }));
  await waitFor(() => assert.equal(v.getByRole('combobox', { name: 'skill:flow 取代' }).value, 'old-flow'));
  fireEvent.click(v.getByRole('button', { name: '正式启用' }));
  await waitFor(() => assert.equal(calls.length, 1)); assert.deepEqual(calls[0][2], { retained_removals: [], ...decisions });
});

for (const action of ['install', 'activate']) test(`${action} submission shows backend replacement consumer reason`, async () => {
  installed = action === 'activate'; legacy = true;
  const reason = '『逐项』还在被『表格批量（flow）』使用，请把使用它的能力也一起取代或下线';
  submitFailure = Object.assign(new Error('当前状态不允许此操作，请刷新后重试。'), {
    error_code: 'content_replacement_blocked', raw_detail: { detail: reason },
  });
  localStorage.setItem('yxdp2:last-content-deployment', 'dep'); const v = render(<Page />);
  await waitFor(() => assert.ok(v.getByRole('button', { name: `回到当前第 ${installed ? 5 : 2} 步` })));
  fireEvent.click(v.getByRole('button', { name: `回到当前第 ${installed ? 5 : 2} 步` }));
  fireEvent.change(v.getByRole('combobox', { name: 'skill:new 取代' }), { target: { value: 'old' } });
  if (!installed) fireEvent.click(v.getByRole('checkbox', { name: /已确认维护窗口/ }));
  fireEvent.click(v.getByRole('button', { name: installed ? '正式启用' : '安装到暂存区' }));
  await waitFor(() => assert.ok(v.getByText(reason)));
  assert.equal(calls.length, 1); assert.equal(calls[0][2].replacements['skill:new'], 'old');
});

for (const latest of [[], [{ asset_key: 'skill:changed', asset_type: 'skill', label: '新增下线能力', blockers: [] }]]) {
  test(`activation mismatch replaces stale list and clears checks (${latest.length} latest)`, async () => {
    installed = true; decisions = { confirmed_removals: ['skill:old', 'kb:old'], replacements: { 'skill:new': 'old' } };
    submitFailure = Object.assign(new Error('待下线清单已重新检查，请逐项重新确认'), {
      error_code: 'managed_asset_removal_confirmation_mismatch', raw_detail: { removals: latest },
    });
    localStorage.setItem('yxdp2:last-content-deployment', 'dep'); const v = render(<Page />);
    await waitFor(() => assert.ok(v.getByRole('button', { name: '回到当前第 5 步' })));
    fireEvent.click(v.getByRole('button', { name: '回到当前第 5 步' }));
    fireEvent.click(v.getByRole('button', { name: '正式启用' }));
    await waitFor(() => assert.ok(v.getByText('待下线清单已重新检查，请逐项重新确认')));
    assert.equal(v.queryByRole('checkbox', { name: '确认下线 旧能力' }), null);
    assert.equal(v.queryByRole('checkbox', { name: '确认下线 旧资料' }), null);
    assert.equal(v.getByRole('combobox', { name: 'skill:new 取代' }).value, 'old');
    if (latest.length) {
      assert.equal(v.getByRole('checkbox', { name: '确认下线 新增下线能力' }).getAttribute('aria-checked'), 'false');
      assert.equal(v.getByRole('button', { name: '正式启用' }).disabled, true);
      fireEvent.click(v.getByRole('checkbox', { name: '确认下线 新增下线能力' }));
    }
    submitFailure = null; fireEvent.click(v.getByRole('button', { name: '正式启用' }));
    await waitFor(() => assert.equal(calls.length, 2));
    assert.deepEqual(calls[1][2].confirmed_removals, latest.map(item => item.asset_key));
  });
}

test('same-key changed list still clears previous confirmation and displays latest blocker', async () => {
  installed = true; decisions = { confirmed_removals: ['skill:old', 'kb:old'] };
  submitFailure = Object.assign(new Error('请重新确认'), { error_code: 'managed_asset_removal_confirmation_mismatch', raw_detail: {
    removals: [{ asset_key: 'skill:old', asset_type: 'skill', label: '旧能力', blockers: [{ code: 'in_use', detail: '新增引用阻断' }] }],
  } });
  localStorage.setItem('yxdp2:last-content-deployment', 'dep'); const v = render(<Page />);
  await waitFor(() => assert.ok(v.getByRole('button', { name: '回到当前第 5 步' })));
  fireEvent.click(v.getByRole('button', { name: '回到当前第 5 步' })); fireEvent.click(v.getByRole('button', { name: '正式启用' }));
  await waitFor(() => assert.ok(v.getByText('新增引用阻断')));
  assert.equal(v.getByRole('checkbox', { name: '确认下线 旧能力' }).getAttribute('aria-checked'), 'false');
  assert.equal(v.getByRole('button', { name: '正式启用' }).disabled, true);
});

for (const isInstalled of [false, true]) test(`legacy missing list offers recheck and retains stage (installed=${isInstalled})`, async () => {
  installed = isInstalled; missingRemovals = true;
  localStorage.setItem('yxdp2:last-content-deployment', 'dep'); const v = render(<Page />);
  await waitFor(() => assert.ok(v.getByRole('button', { name: '重新预检下线清单' })));
  fireEvent.click(v.getByRole('button', { name: `回到当前第 ${isInstalled ? 5 : 2} 步` }));
  const action = isInstalled ? '正式启用' : '安装到暂存区';
  assert.equal(v.getByRole('button', { name: action }).disabled, true);
  fireEvent.click(v.getByRole('button', { name: '重新预检下线清单' }));
  await waitFor(() => assert.ok(v.getByRole('checkbox', { name: '确认下线 旧能力' })));
  assert.deepEqual(calls, [['preflight']]);
  assert.equal(v.queryByRole('button', { name: '重新预检下线清单' }), null);
  assert.equal(v.getByRole('button', { name: action }).disabled, true);
});

test('jointly replacing consumer resolves its removal blocker; deselecting blocks again', async () => {
  referenceBlocked = true; const v = await load();
  assert.equal(v.getByRole('checkbox', { name: '确认下线 旧能力' }).disabled, true);
  fireEvent.change(v.getByRole('combobox', { name: 'skill:flow 取代' }), { target: { value: 'old-flow' } });
  assert.equal(v.getByRole('checkbox', { name: '确认下线 旧能力' }).disabled, false);
  for (const name of [/已确认维护窗口/, '确认下线 旧能力', '确认下线 旧资料']) fireEvent.click(v.getByRole('checkbox', { name }));
  assert.equal(v.getByRole('button', { name: '安装到暂存区' }).disabled, false);
  fireEvent.change(v.getByRole('combobox', { name: 'skill:flow 取代' }), { target: { value: '' } });
  assert.equal(v.getByRole('button', { name: '安装到暂存区' }).disabled, true);
});

test('actual ready-to-activate step 4 exposes the checklist after legacy recheck', async () => {
  installed = true; missingRemovals = true; activationStep = 4;
  localStorage.setItem('yxdp2:last-content-deployment', 'dep'); const v = render(<Page />);
  await waitFor(() => assert.ok(v.getByRole('button', { name: '重新预检下线清单' })));
  fireEvent.click(v.getByRole('button', { name: '重新预检下线清单' }));
  await waitFor(() => assert.ok(v.getByRole('checkbox', { name: '确认下线 旧能力' })));
  assert.equal(v.getByRole('button', { name: '正式启用' }).disabled, true);
  for (const name of ['确认下线 旧能力', '确认下线 旧资料']) fireEvent.click(v.getByRole('checkbox', { name }));
  assert.equal(v.getByRole('button', { name: '正式启用' }).disabled, false);
});

import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { JSDOM } from 'jsdom';

const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://127.0.0.1/' });
for (const key of ['window', 'document', 'navigator', 'HTMLElement', 'HTMLInputElement', 'HTMLSelectElement', 'Element', 'Node', 'NodeFilter', 'DocumentFragment', 'MutationObserver', 'Event', 'CustomEvent', 'localStorage', 'sessionStorage']) {
  Object.defineProperty(globalThis, key, { value: (dom.window as any)[key], configurable: true });
}
Object.assign(globalThis, { React, self: dom.window, IS_REACT_ACT_ENVIRONMENT: true,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  requestAnimationFrame: (fn: () => void) => setTimeout(fn, 0), cancelAnimationFrame: clearTimeout });
const { render, fireEvent, screen, waitFor, cleanup, act } = require('@testing-library/react') as typeof import('@testing-library/react');
const { AppRouterContext } = require('next/dist/shared/lib/app-router-context.shared-runtime');
const { PatientRecordPicker } = require('../chat/PatientRecordPicker');
const { RecordPicker } = require('../skill-run/RecordPicker');
const router = { push() {}, replace() {}, back() {}, forward() {}, refresh() {}, prefetch: async () => {} };
const rows = Array.from({ length: 115 }, (_, i) => ({ encounter_id: `e${i}`, uploaded_by: 'u',
  display_summary: `患者${i}`, hospital: '医院', source: null, identifier_summary: [{ identifier_type: 'medical_record_no', raw_value: `CASE-${i}` }],
  encounter_time: null, created_at: '2026-11-06', revision: 1, default_readable_version_id: `v${i}`, default_run_ready: true,
  version_count: 3, active_version_count: 2, voided_version_count: 1, voided: false }));
const calls: URL[] = [];
let failMore = false;
let held: { resolve: (response: Response) => void } | undefined;
function response(data: unknown) { return new Response(JSON.stringify({ success: true, data }), { headers: { 'Content-Type': 'application/json' } }); }
function installFetch() {
  globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
    assert.ok(!init?.method || init.method === 'GET', 'material selection must not write');
    const url = new URL(String(input), 'http://127.0.0.1'); calls.push(url);
    if (url.pathname.endsWith('/versions')) return response({ items: [
      { version_id: 'old-fixed', upload_sequence: 1, status: 'active', processing: { classification: { run_ready: true } } },
      { version_id: 'not-ready', upload_sequence: 2, status: 'active', processing: { classification: { run_ready: false } } },
      { version_id: 'voided', upload_sequence: 3, status: 'voided', processing: { classification: { run_ready: true } } },
    ], total: 3 });
    assert.ok(url.pathname.endsWith('/patient-records/encounters'));
    if (url.searchParams.get('q') === 'held') return new Promise<Response>(resolve => { held = { resolve }; });
    const offset = Number(url.searchParams.get('offset'));
    if (failMore && offset) return new Response('{}', { status: 500 });
    const q = url.searchParams.get('q') || '';
    const matches = rows.filter(row => !q || row.display_summary.includes(q) || row.identifier_summary[0].raw_value.includes(q));
    const items = matches.slice(offset, offset + Number(url.searchParams.get('limit')));
    return response({ items, total: matches.length, selectable_count: matches.length, returned_count: items.length,
      location_options: ['医院', '第二院'], organizing_count: 0 });
  }) as typeof fetch;
}
afterEach(() => { cleanup(); calls.length = 0; failMore = false; held = undefined; });
function mount(kind: 'chat' | 'run', onSelect: (value: any) => void = () => {}) {
  installFetch();
  return render(kind === 'chat'
    ? <AppRouterContext.Provider value={router}><PatientRecordPicker open mode="select_material" onClose={() => {}} onSelect={onSelect} /></AppRouterContext.Provider>
    : <RecordPicker open skillId="s" value={[]} onOpenChange={() => {}} onConfirm={onSelect} />);
}
const encounterCalls = () => calls.filter(url => url.pathname.endsWith('/encounters'));
async function ready(kind: 'chat' | 'run') {
  await waitFor(() => assert.ok(kind === 'chat' ? screen.getByRole('button', { name: /CASE-0/ }) : screen.getByLabelText('选择患者0')));
}

for (const kind of ['chat', 'run'] as const) {
  test(`${kind}: first screen fetches exactly one page, even with more results`, async () => {
    mount(kind); await ready(kind);
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 250)); });
    assert.equal(encounterCalls().length, 1);
    assert.equal(encounterCalls()[0].searchParams.get('limit'), '50');
    assert.equal(encounterCalls()[0].searchParams.get('offset'), '0');
    assert.equal(screen.queryByText('患者100'), null);
    if (kind === 'run') assert.ok(screen.getByRole('option', { name: '第二院' }));
  });

  test(`${kind}: paging is explicit, search uses backend q and resets the page`, async () => {
    mount(kind); await ready(kind);
    fireEvent.click(screen.getByRole('button', { name: kind === 'chat' ? '加载更多' : '下一页' }));
    await waitFor(() => assert.ok(kind === 'chat' ? screen.getByRole('button', { name: /CASE-50 / }) : screen.getByLabelText('选择患者50')));
    assert.equal(encounterCalls().length, 2);
    assert.equal(encounterCalls()[1].searchParams.get('offset'), '50');
    if (kind === 'chat') assert.ok(screen.getByRole('button', { name: /CASE-0 / }));
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索病历' }), { target: { value: ' CASE-114 ' } });
    await waitFor(() => assert.ok(kind === 'chat' ? screen.getByRole('button', { name: /CASE-114/ }) : screen.getByLabelText('选择患者114')));
    const search = encounterCalls().at(-1)!;
    assert.equal(search.searchParams.get('q'), 'CASE-114'); assert.equal(search.searchParams.get('offset'), '0');
    assert.equal(kind === 'chat' ? screen.queryByRole('button', { name: /CASE-0 / }) : screen.queryByLabelText('选择患者0'), null);
    if (kind === 'chat') assert.equal(screen.queryByRole('button', { name: '加载更多' }), null);
  });

  test(`${kind}: explicit older version stays fixed and unavailable versions cannot be chosen`, async () => {
    let selected: any;
    mount(kind, value => { selected = value; }); await ready(kind);
    fireEvent.click(kind === 'chat' ? screen.getByRole('button', { name: /CASE-0 / }) : screen.getByRole('button', { name: '选择患者0的版本' }));
    await waitFor(() => assert.equal(screen.getAllByRole('button', { name: '选择此版' }).length, 3));
    const buttons = screen.getAllByRole('button', { name: '选择此版' }) as HTMLButtonElement[];
    assert.deepEqual(buttons.map(button => button.disabled), [false, true, true]);
    fireEvent.click(buttons[0]);
    if (kind === 'run') fireEvent.click(screen.getByRole('button', { name: '确定（1 份）' }));
    assert.equal(kind === 'chat' ? selected.versionId : selected[0].version_id, 'old-fixed');
    assert.equal(kind === 'chat' ? selected.encounterId : selected[0].encounter_id, 'e0');
    assert.equal(encounterCalls().length, 1);
  });

  test(`${kind}: late search response cannot replace newer results`, async () => {
    mount(kind); await ready(kind);
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'held' } });
    await waitFor(() => assert.ok(held));
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'CASE-114' } });
    await waitFor(() => assert.ok(kind === 'chat' ? screen.getByRole('button', { name: /CASE-114/ }) : screen.getByLabelText('选择患者114')));
    await act(async () => { held!.resolve(response({ items: [rows[0]], total: 1, selectable_count: 1, returned_count: 1 })); });
    assert.equal(kind === 'chat' ? screen.queryByRole('button', { name: /CASE-0 / }) : screen.queryByLabelText('选择患者0'), null);
  });
}

test('chat: failed load-more preserves first page and retry uses the same offset', async () => {
  mount('chat'); await ready('chat'); failMore = true;
  fireEvent.click(screen.getByRole('button', { name: '加载更多' }));
  await waitFor(() => assert.ok(screen.getByRole('alert')));
  assert.ok(screen.getByRole('button', { name: /CASE-0 / }));
  failMore = false; fireEvent.click(screen.getByRole('button', { name: '重试' }));
  await waitFor(() => assert.ok(screen.getByRole('button', { name: /CASE-50 / })));
  assert.deepEqual(encounterCalls().map(url => url.searchParams.get('offset')), ['0', '50', '50']);
});

test('chat: back from versions keeps loaded pages and search without another list request', async () => {
  mount('chat'); await ready('chat');
  fireEvent.click(screen.getByRole('button', { name: '加载更多' }));
  await waitFor(() => assert.ok(screen.getByRole('button', { name: /CASE-50 / })));
  fireEvent.click(screen.getByRole('button', { name: /CASE-50 / }));
  await waitFor(() => assert.ok(screen.getByText(/第 1 版/)));
  fireEvent.click(screen.getByRole('button', { name: '返回就诊列表' }));
  assert.ok(screen.getByRole('button', { name: /CASE-50 / })); assert.equal(encounterCalls().length, 2);
});

test('run: chosen old version survives paging and can be deselected when the default is unavailable', async () => {
  rows[0].default_run_ready = false;
  try {
    let selected: any;
    mount('run', value => { selected = value; });
    await waitFor(() => assert.ok(screen.getByRole('button', { name: '选择患者0的版本' })));
    fireEvent.click(screen.getByRole('button', { name: '选择患者0的版本' }));
    await waitFor(() => assert.equal(screen.getAllByRole('button', { name: '选择此版' }).length, 3));
    fireEvent.click(screen.getAllByRole('button', { name: '选择此版' })[0]);
    assert.ok(screen.getByText('已固定第 1 版'));
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    await waitFor(() => assert.ok(screen.getByLabelText('选择患者50')));
    fireEvent.click(screen.getByRole('button', { name: '上一页' })); await ready('run');
    assert.equal((screen.getByLabelText('选择患者0') as HTMLInputElement).checked, true);
    fireEvent.click(screen.getByRole('button', { name: '确定（1 份）' }));
    assert.equal(selected[0].version_id, 'old-fixed');
    fireEvent.click(screen.getByLabelText('选择患者0'));
    assert.ok(screen.getByRole('button', { name: '确定（0 份）' }));
  } finally { rows[0].default_run_ready = true; }
});

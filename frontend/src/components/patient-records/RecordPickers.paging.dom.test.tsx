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
let intercept: ((url: URL) => Response | Promise<Response> | undefined) | undefined;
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
    const intercepted = intercept?.(url);
    if (intercepted) return intercepted;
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
afterEach(() => { cleanup(); calls.length = 0; failMore = false; held = undefined; intercept = undefined; });
function mount(kind: 'chat' | 'run', onSelect: (value: any) => void = () => {}, strict = false) {
  installFetch();
  const picker = kind === 'chat'
    ? <AppRouterContext.Provider value={router}><PatientRecordPicker open mode="select_material" onClose={() => {}} onSelect={onSelect} /></AppRouterContext.Provider>
    : <RecordPicker open skillId="s" value={[]} onOpenChange={() => {}} onConfirm={onSelect} />;
  return render(strict ? <React.StrictMode>{picker}</React.StrictMode> : picker);
}
const encounterCalls = () => calls.filter(url => url.pathname.endsWith('/encounters'));
test('formal picker uses a safe title and links the version summary without hospital filters', async () => {
  intercept = () => pageResponse([{ ...rows[0], visit_summary: {
    diagnosis: { value: '合成诊断', detail_id: 'visit-detail', start: 2, end: 6 },
    surgery: { value: '合成甲术；合成乙术', detail_id: 'visit-detail', unit_id: 'first-unit', start: 26, end: 30 },
  } } as typeof rows[number]]);
  mount('run');
  await screen.findByRole('checkbox', { name: '选择病案号 CASE-0' });
  assert.equal(screen.queryByLabelText('医院或来源'), null);
  assert.equal(screen.queryByText('患者0'), null);
  fireEvent.click(screen.getByText("就诊概要出处"));
  assert.equal(screen.getByRole('link', { name: '合成诊断' }).getAttribute('href'),
    '/patient-records/e0?version=v0&detail=visit-detail&start=2&end=6');
  assert.equal(screen.getByRole('link', { name: '合成甲术；合成乙术' }).getAttribute('href'),
    '/patient-records/e0?version=v0&detail=visit-detail&start=26&end=30&unit=first-unit');
  assert.equal(screen.queryByText('手术：未记录'), null);
});
async function ready(kind: 'chat' | 'run') {
  await waitFor(() => assert.ok(kind === 'chat' ? screen.getByRole('button', { name: /CASE-0/ }) : screen.getByLabelText('选择病案号 CASE-0')));
}
function choices(kind: 'chat' | 'run', index: number) {
  return kind === 'chat'
    ? screen.queryAllByRole('button', { name: new RegExp(`CASE-${index} `) })
    : screen.queryAllByLabelText(`选择病案号 CASE-${index}`);
}
function pageResponse(items: typeof rows, total = items.length) {
  return response({ items, total, selectable_count: total, returned_count: items.length });
}

for (const kind of ['chat', 'run'] as const) {
  for (const strict of [false, true]) {
    test(`${kind}${strict ? ' StrictMode' : ''}: search replaces loaded pages and deduplicates encounter IDs`, async () => {
      intercept = url => url.searchParams.get('q') === 'CASE-114' ? pageResponse([rows[114], rows[114]]) : undefined;
      mount(kind, undefined, strict); await ready(kind);
      fireEvent.click(screen.getByRole('button', { name: kind === 'chat' ? '加载更多' : '下一页' }));
      await waitFor(() => assert.equal(choices(kind, 50).length, 1));
      fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'CASE-114' } });
      await waitFor(() => assert.equal(choices(kind, 114).length, 1));
      assert.equal(choices(kind, 0).length, 0);
      assert.equal(choices(kind, 50).length, 0);
      assert.deepEqual(encounterCalls().map(url => [url.searchParams.get('q'), url.searchParams.get('offset')]),
        [[null, '0'], [null, '50'], ['CASE-114', '0']]);
    });
  }

  test(`${kind} StrictMode: rapid input discards stale success, error and loading updates`, async () => {
    const pending = new Map<string, (response: Response) => void>();
    intercept = url => {
      const q = url.searchParams.get('q');
      return q === 'CASE-1' || q === 'CASE-11' || q === 'CASE-114'
        ? new Promise<Response>(resolve => { pending.set(q, resolve); }) : undefined;
    };
    mount(kind, undefined, true); await ready(kind);
    for (const q of ['CASE-1', 'CASE-11', 'CASE-114']) {
      fireEvent.change(screen.getByRole('searchbox'), { target: { value: q } });
      await waitFor(() => assert.ok(pending.has(q)));
    }
    await act(async () => { pending.get('CASE-11')!(new Response('{}', { status: 500 })); });
    assert.equal(screen.queryByRole('alert'), null);
    assert.equal(choices(kind, 114).length, 0);
    if (kind === 'chat') assert.ok(screen.getByRole('status'));
    else assert.equal(document.querySelector('[aria-busy]')?.getAttribute('aria-busy'), 'true');
    await act(async () => { pending.get('CASE-114')!(pageResponse([rows[114]])); });
    await waitFor(() => assert.equal(choices(kind, 114).length, 1));
    await act(async () => { pending.get('CASE-1')!(pageResponse([rows[1]], 115)); });
    assert.equal(choices(kind, 1).length, 0);
    assert.equal(choices(kind, 114).length, 1);
    assert.equal(screen.queryByRole('alert'), null);
    assert.ok(!screen.queryByRole('button', { name: '加载更多' }));
    if (kind === 'run') assert.match(screen.getByText(/共 1 份 · 第 1/).textContent || '', /第 1 \/ 1 页/);
  });

  test(`${kind} StrictMode: keystrokes within debounce send only the final query`, async () => {
    mount(kind, undefined, true); await ready(kind);
    for (const q of ['C', 'CA', 'CASE-', 'CASE-1', 'CASE-11', 'CASE-114']) {
      fireEvent.change(screen.getByRole('searchbox'), { target: { value: q } });
    }
    await waitFor(() => assert.equal(choices(kind, 114).length, 1));
    assert.deepEqual(encounterCalls().map(url => url.searchParams.get('q')), [null, 'CASE-114']);
  });

  test(`${kind} StrictMode: equal medical record numbers with distinct encounter IDs remain separate`, async () => {
    intercept = url => url.searchParams.get('q') === 'CASE-114'
      ? pageResponse([rows[114], { ...rows[114], encounter_id: 'another-encounter', default_readable_version_id: 'another-version' }]) : undefined;
    mount(kind, undefined, true); await ready(kind);
    fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'CASE-114' } });
    await waitFor(() => assert.equal(choices(kind, 114).length, 2));
    assert.equal(choices(kind, 0).length, 0);
  });
}

test('chat StrictMode: overlapping load-more page appends unique encounters and stops at the last server page', async () => {
  intercept = url => Number(url.searchParams.get('offset')) === 50
    ? pageResponse([rows[49], ...rows.slice(50, 99)], 100) : pageResponse(rows.slice(0, 50), 100);
  mount('chat', undefined, true); await ready('chat');
  fireEvent.click(screen.getByRole('button', { name: '加载更多' }));
  await waitFor(() => assert.equal(choices('chat', 98).length, 1));
  assert.equal(choices('chat', 0).length, 1);
  assert.equal(choices('chat', 49).length, 1);
  assert.equal(screen.queryAllByRole('button', { name: /CASE-/ }).length, 99);
  assert.ok(!screen.queryByRole('button', { name: '加载更多' }));
  assert.deepEqual(encounterCalls().map(url => url.searchParams.get('offset')), ['0', '50']);
});

test('chat StrictMode: a late load-more response cannot append to a newer search', async () => {
  let resolveMore: ((response: Response) => void) | undefined;
  intercept = url => Number(url.searchParams.get('offset')) === 50
    ? new Promise<Response>(resolve => { resolveMore = resolve; }) : undefined;
  mount('chat', undefined, true); await ready('chat');
  fireEvent.click(screen.getByRole('button', { name: '加载更多' }));
  await waitFor(() => assert.ok(resolveMore));
  fireEvent.change(screen.getByRole('searchbox'), { target: { value: 'CASE-114' } });
  await waitFor(() => assert.equal(choices('chat', 114).length, 1));
  await act(async () => { resolveMore!(pageResponse(rows.slice(50, 100), 115)); });
  assert.equal(choices('chat', 50).length, 0);
  assert.equal(choices('chat', 114).length, 1);
  assert.ok(!screen.queryByRole('button', { name: '加载更多' }));
});

for (const kind of ['chat', 'run'] as const) {
  test(`${kind}: first screen fetches exactly one page, even with more results`, async () => {
    mount(kind); await ready(kind);
    await act(async () => { await new Promise(resolve => setTimeout(resolve, 250)); });
    assert.equal(encounterCalls().length, 1);
    assert.equal(encounterCalls()[0].searchParams.get('limit'), '50');
    assert.equal(encounterCalls()[0].searchParams.get('offset'), '0');
    assert.equal(screen.queryByText('患者100'), null);
    if (kind === 'run') assert.equal(screen.queryByRole('option', { name: '第二院' }), null);
  });

  test(`${kind}: paging is explicit, search uses backend q and resets the page`, async () => {
    mount(kind); await ready(kind);
    fireEvent.click(screen.getByRole('button', { name: kind === 'chat' ? '加载更多' : '下一页' }));
    await waitFor(() => assert.ok(kind === 'chat' ? screen.getByRole('button', { name: /CASE-50 / }) : screen.getByLabelText('选择病案号 CASE-50')));
    assert.equal(encounterCalls().length, 2);
    assert.equal(encounterCalls()[1].searchParams.get('offset'), '50');
    if (kind === 'chat') assert.ok(screen.getByRole('button', { name: /CASE-0 / }));
    fireEvent.change(screen.getByRole('searchbox', { name: '搜索病历' }), { target: { value: ' CASE-114 ' } });
    await waitFor(() => assert.ok(kind === 'chat' ? screen.getByRole('button', { name: /CASE-114/ }) : screen.getByLabelText('选择病案号 CASE-114')));
    const search = encounterCalls().at(-1)!;
    assert.equal(search.searchParams.get('q'), 'CASE-114'); assert.equal(search.searchParams.get('offset'), '0');
    assert.equal(kind === 'chat' ? screen.queryByRole('button', { name: /CASE-0 / }) : screen.queryByLabelText('选择病案号 CASE-0'), null);
    if (kind === 'chat') assert.ok(!screen.queryByRole('button', { name: '加载更多' }));
  });

  test(`${kind}: explicit older version stays fixed and unavailable versions cannot be chosen`, async () => {
    let selected: any;
    mount(kind, value => { selected = value; }); await ready(kind);
    fireEvent.click(kind === 'chat' ? screen.getByRole('button', { name: /CASE-0 / }) : screen.getByRole('button', { name: '选择病案号 CASE-0的版本' }));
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
    await waitFor(() => assert.ok(kind === 'chat' ? screen.getByRole('button', { name: /CASE-114/ }) : screen.getByLabelText('选择病案号 CASE-114')));
    await act(async () => { held!.resolve(response({ items: [rows[0]], total: 1, selectable_count: 1, returned_count: 1 })); });
    assert.equal(kind === 'chat' ? screen.queryByRole('button', { name: /CASE-0 / }) : screen.queryByLabelText('选择病案号 CASE-0'), null);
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
    await waitFor(() => assert.ok(screen.getByRole('button', { name: '选择病案号 CASE-0的版本' })));
    fireEvent.click(screen.getByRole('button', { name: '选择病案号 CASE-0的版本' }));
    await waitFor(() => assert.equal(screen.getAllByRole('button', { name: '选择此版' }).length, 3));
    fireEvent.click(screen.getAllByRole('button', { name: '选择此版' })[0]);
    assert.ok(screen.getByText('已固定第 1 版'));
    fireEvent.click(screen.getByRole('button', { name: '下一页' }));
    await waitFor(() => assert.ok(screen.getByLabelText('选择病案号 CASE-50')));
    fireEvent.click(screen.getByRole('button', { name: '上一页' })); await ready('run');
    assert.equal((screen.getByLabelText('选择病案号 CASE-0') as HTMLInputElement).checked, true);
    fireEvent.click(screen.getByRole('button', { name: '确定（1 份）' }));
    assert.equal(selected[0].version_id, 'old-fixed');
    fireEvent.click(screen.getByLabelText('选择病案号 CASE-0'));
    assert.ok(screen.getByRole('button', { name: '确定（0 份）' }));
  } finally { rows[0].default_run_ready = true; }
});

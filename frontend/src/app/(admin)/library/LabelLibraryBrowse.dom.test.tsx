import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';

const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/library' });
for (const [key, value] of Object.entries({
  window: dom.window, self: dom.window, document: dom.window.document, navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement, HTMLInputElement: dom.window.HTMLInputElement,
  HTMLSelectElement: dom.window.HTMLSelectElement, DocumentFragment: dom.window.DocumentFragment,
  Element: dom.window.Element, Node: dom.window.Node, MutationObserver: dom.window.MutationObserver,
  Event: dom.window.Event, CustomEvent: dom.window.CustomEvent,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
  localStorage: { getItem: () => null, setItem() {}, removeItem() {} }, React,
})) Object.defineProperty(globalThis, key, { value, configurable: true });
Object.defineProperty(dom.window, 'matchMedia', {
  value: () => ({ matches: false, addEventListener() {}, removeEventListener() {} }),
});
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
dom.window.HTMLElement.prototype.scrollIntoView = () => {};
process.env.NEXT_PUBLIC_API_BASE_URL = 'http://localhost/api/v1';

function stub(name: string, exports: unknown) {
  const path = require.resolve(name);
  require.cache[path] = { id: path, filename: path, loaded: true, exports } as never;
}
let queryString = '';
stub('next/navigation', {
  useRouter: () => ({ push() {} }), useSearchParams: () => new URLSearchParams(queryString),
});
let role = 'member';
const auth = () => ({ user: { user_id: 'synthetic', role } });
stub('../../../lib/auth-context', { useAuth: auth, useOptionalAuth: auth });
stub('../../../components/layout/header', { Header: () => <div /> });
stub('../../../components/layout/main', { Main: ({ children }: { children: React.ReactNode }) => <main>{children}</main> });
stub('./library.css', {});
stub('./LibraryManagementMenu', { LibraryManagementMenu: () => <div /> });
for (const name of ['FolderTree', 'FileDetailPanel', 'DuplicateFileManagerDialog']) {
  stub(`../../../components/library/${name}`, { __esModule: true, default: () => <div /> });
}
stub('../../../components/library/FileTable', {__esModule:true, default: (props: Record<string,string>) =>
  <div data-testid="file-table" data-q={props.initialSearchText} data-type={props.initialDocType} data-category={props.category}/>});
stub('../../../components/library/UploadDialog', {__esModule:true, default: (props: Record<string,string>) => props.open
  ? <div data-testid="upload-dialog" data-type={props.initialDocType} data-scope={props.targetScope}/> : null});
stub('../../../components/library/StorageIntegrityManagerDialog', { StorageIntegrityManagerDialog: () => <div /> });
stub('../../../components/document-distillation/LibraryDocumentOrganizationDialog', { LibraryDocumentOrganizationDialog: () => <div /> });

const PACKAGE = {
  available: true, package_version: 'browse-test-v1', data_license: '测试授权状态',
  source_label: 'synthetic', label_count: 41,
};
const ENTRY = {
  label_id: 'test:1', generic_name: 'Alpha片', trade_name: '商品1', manufacturer: '测试厂家',
  specs: ['10mg', '20mg'], approvals: ['国药准字 H00000001'],
};
const SECOND = { ...ENTRY, label_id: 'test:2', generic_name: 'Beta片' };
const DETAIL = {
  ...ENTRY, english_name: 'English 1', holder: '测试持有人', dosage_form: '片剂',
  approved_at: null, revised_at: null, ingredients: [{ name: '合成成分1', english_name: 'Ingredient 1' }],
  source_metadata: {
    source_category: '原网站分类值', classification_tree_reference: '未核实的树路径',
    specification_variants: ['配套规格片段'],
  },
  package_version: 'browse-test-v1', sections: [
    { section: '适应症', text: '原文第一行\n原文第二行', items: [] },
    { section: '用法用量', text: null, items: [
      { item_no: 1, content: '第一条原文', table_rows: [['列一', '列二'], ['值一', '值二']] },
      { item_no: 2, content: '第二条原文', table_rows: [] },
    ] },
  ],
};
let mode = 'available';
const calls: { url: URL; method: string }[] = [];
let heldDetail: (() => void) | null = null;
let heldList: (() => void) | null = null;
globalThis.fetch = (async (input: RequestInfo | URL, init?: RequestInit) => {
  const url = new URL(String(input), 'http://localhost');
  calls.push({ url, method: init?.method || 'GET' });
  const reply = (data: unknown, status = 200) => new Response(JSON.stringify({ success: status === 200, data,
    error: status === 200 ? null : { message: '暂时加载不了' } }), { status });
  if (url.pathname.endsWith('/label-library/package')) {
    if (mode === 'network-failure') throw new Error('offline');
    if (mode === 'unconfigured' || mode === 'load-failure') return reply({ ...PACKAGE, available: false,
      reason: mode === 'unconfigured' ? '药品说明书库尚未配置，请联系管理员。' : '药品说明书库暂时加载不了，请联系管理员检查数据包。' });
    return reply(PACKAGE);
  }
  if (url.pathname.endsWith('/label-library/labels')) {
    if (mode === 'list-loading') await new Promise<void>((resolve) => { heldList = resolve; });
    const q = url.searchParams.get('q');
    if (q === 'fail') return reply(null, 503);
    return reply({ items: q === 'empty' ? [] : Number(url.searchParams.get('offset')) > 0 ? [SECOND] : [ENTRY, SECOND],
      total: q === 'empty' ? 0 : 41, limit: Number(url.searchParams.get('limit')),
      offset: Number(url.searchParams.get('offset')), package_version: 'browse-test-v1' });
  }
  if (url.pathname.includes('/label-library/labels/')) {
    if (mode === 'race' && decodeURIComponent(url.pathname).endsWith('test:1')) {
      await new Promise<void>((resolve) => { heldDetail = resolve; });
    }
    if (mode === 'detail-failure') return reply(null, 503);
    return reply(decodeURIComponent(url.pathname).endsWith('test:2') ? { ...DETAIL, ...SECOND } : DETAIL);
  }
  return reply({ system_kb_tab: false });
}) as typeof fetch;

async function run() {
  const { act, cleanup, fireEvent, render, waitFor, within } = await import('@testing-library/react');
  const { default: Page } = await import('./page');

  for (const [state, message] of [
    ['unconfigured', /尚未配置/], ['load-failure', /暂时加载不了/], ['network-failure', /暂时加载不了/],
  ] as const) {
    mode = state;
    let view!: ReturnType<typeof render>;
    await act(async () => { view = render(<Page />); });
    assert.equal(view.queryByRole('tab', { name: '药品说明书库' }), null);
    for (const name of ['我的文件', '对话附件', 'AI 生成']) {
      fireEvent.mouseDown(view.getByRole('tab', { name }), { button: 0, ctrlKey: false });
      assert.equal(view.queryByText(message), null);
      assert.equal(view.queryByRole('status'), null);
    }
    cleanup();
    console.log(`PASS ${state}: tab hidden and no notice on any available tab`);
  }

  async function openLibrary() {
    const view = render(<Page />);
    const tab = await view.findByRole('tab', { name: '药品说明书库' });
    fireEvent.mouseDown(tab, { button: 0, ctrlKey: false });
    await view.findByRole('table', { name: '说明书列表' });
    assert.equal(view.queryByTestId('library-upload-action'), null);
    return view;
  }

  const listCalls = () => calls.filter(({ url }) => url.pathname.endsWith('/label-library/labels'));
  const paginationButtons = (view: Awaited<ReturnType<typeof openLibrary>>) =>
    within(view.getByText(/^共 \d+ 条$/).parentElement!).getAllByRole('button') as HTMLButtonElement[];

  mode = 'available';
  {
    const view = await openLibrary();
    assert.ok(view.getByText('共 41 份说明书'));
    assert.equal(view.queryByText(/browse-test-v1|测试授权状态|技术详情/), null);
    assert.ok(view.getByText('说明书列表').closest('.library-main-header.library-pane-header'));
    const search = view.getByRole('textbox', { name: '搜索说明书' });
    assert.ok(search.closest('.file-table-toolbar'));
    for (const cls of ['h-8', 'w-[160px]', 'text-caption-light']) assert.ok(search.classList.contains(cls));
    assert.equal(view.queryByRole('button', { name: /^搜索$/ }), null);
    const before = listCalls().length;
    fireEvent.change(search, { target: { value: '合成' } });
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 150)); });
    assert.equal(listCalls().length, before);
    fireEvent.change(search, { target: { value: '合成成分1' } });
    await act(async () => { await new Promise((resolve) => setTimeout(resolve, 180)); });
    assert.equal(listCalls().length, before, 'new input restarts the 300ms debounce');
    await waitFor(() => assert.equal(listCalls().length, before + 1));
    assert.equal(listCalls().slice(-1)[0]!.url.searchParams.get('q'), '合成成分1');
    const list = await view.findByRole('table', { name: '说明书列表' });
    assert.ok(list.closest('.file-table-scroll'));
    assert.ok(list.classList.contains('text-caption-light'));
    assert.ok(list.classList.contains('min-w-[600px]'));
    for (const text of ['商品1', '测试厂家', '10mg、20mg', '国药准字 H00000001']) assert.ok(within(list).getAllByText(text).length);
    fireEvent.click(within(list).getByRole('button', { name: 'Alpha片' }));
    const panel = view.getByRole('complementary', { name: '说明书详情' });
    await within(panel).findByRole('heading', { name: 'Alpha片' });
    assert.ok(within(panel).getByText('测试持有人'));
    assert.ok(within(panel).getByText('原文第一行 原文第二行'));
    assert.ok(within(panel).getByText('第一条原文'));
    assert.ok(within(panel).getByText('第二条原文'));
    const reference = within(panel).getByText('来源参考（仅供查阅）').closest('details')!;
    assert.equal(reference.open, false);
    fireEvent.click(within(reference).getByText('来源参考（仅供查阅）'));
    for (const text of ['原网站分类值', '未核实的树路径', '配套规格片段']) {
      assert.ok(within(reference).getByText(text));
      assert.equal(within(list).queryByText(text), null);
    }
    const table = within(panel).getByRole('table', { name: '用法用量表格' });
    assert.equal(within(table).getAllByRole('row').length, 2);
    assert.deepEqual(within(table).getAllByRole('cell').map((cell) => cell.textContent), ['列一', '列二', '值一', '值二']);
    assert.ok(panel.querySelector('details[open]'));
    fireEvent.click(view.getByRole('button', { name: '关闭详情' }));
    await within(panel).findByText('选择一份说明书查看原文。');
    assert.deepEqual(paginationButtons(view).map((button) => button.disabled), [true, true, false, false]);
    assert.equal(view.getByRole('combobox').textContent, '20');
    fireEvent.click(paginationButtons(view)[2]);
    await waitFor(() => assert.ok(calls.some(({ url }) => url.searchParams.get('offset') === '20')));
    await view.findByRole('table', { name: '说明书列表' });
    assert.ok(view.getByText('2 / 3'));
    fireEvent.click(paginationButtons(view)[3]);
    await waitFor(() => assert.equal(listCalls().slice(-1)[0]!.url.searchParams.get('offset'), '40'));
    await view.findByRole('table', { name: '说明书列表' });
    assert.ok(view.getByText('3 / 3'));
    assert.deepEqual(paginationButtons(view).map((button) => button.disabled), [false, false, true, true]);
    fireEvent.click(paginationButtons(view)[1]);
    await view.findByText('2 / 3');
    fireEvent.click(paginationButtons(view)[0]);
    await view.findByText('1 / 3');
    // Search from a later page must reset its offset.
    fireEvent.click(paginationButtons(view)[3]);
    await view.findByText('3 / 3');
    fireEvent.change(search, { target: { value: 'Alpha' } });
    await waitFor(() => assert.equal(listCalls().slice(-1)[0]!.url.searchParams.get('q'), 'Alpha'));
    assert.equal(listCalls().slice(-1)[0]!.url.searchParams.get('offset'), '0');
    await view.findByText('1 / 3');
    // The shared component's page-size selector must change the API limit and reset page.
    fireEvent.click(paginationButtons(view)[3]);
    await view.findByText('3 / 3');
    fireEvent.keyDown(view.getByRole('combobox'), { key: 'ArrowDown' });
    fireEvent.click(await view.findByRole('option', { name: /^10$/ }));
    await waitFor(() => assert.equal(listCalls().slice(-1)[0]!.url.searchParams.get('limit'), '10'));
    assert.equal(listCalls().slice(-1)[0]!.url.searchParams.get('offset'), '0');
    await view.findByText('1 / 5');
    cleanup();
    console.log('PASS debounced search, shared table/header/pagination, page size, metadata, original details and close');
  }
  {
    const view = await openLibrary();
    for (const [q, message] of [['empty', '没有找到说明书，换个关键词试试。'], ['fail', '药品说明书库暂时加载不了，请稍后重试。']]) {
      fireEvent.change(view.getByRole('textbox'), { target: { value: q } });
      await view.findByText(message);
    }
    cleanup();
    console.log('PASS empty search and list failure messages');
  }
  mode = 'available';
  role = 'admin';
  {
    const view = await openLibrary();
    assert.equal(view.queryByText(/browse-test-v1|测试授权状态/), null);
    const disclosure = view.getByText('技术详情').closest('details')!;
    disclosure.open = true;
    fireEvent(disclosure, new Event('toggle'));
    assert.ok(await view.findByText(/browse-test-v1.*测试授权状态/));
    cleanup();
    console.log('PASS administrators see package metadata only after opening technical details');
  }
  role = 'member';

  mode = 'list-loading';
  {
    const view = render(<Page />);
    const tab = await view.findByRole('tab', { name: '药品说明书库' });
    fireEvent.mouseDown(tab, { button: 0, ctrlKey: false });
    await waitFor(() => assert.ok(heldList));
    const loading = view.getByRole('status', { name: '正在查找说明书' });
    assert.ok(loading.querySelector('svg.lucide.animate-spin.h-5.w-5'));
    assert.equal(view.queryByRole('table', { name: '说明书列表' }), null);
    await act(async () => { heldList!(); });
    await view.findByRole('table', { name: '说明书列表' });
    assert.equal(view.queryByRole('status', { name: '正在查找说明书' }), null);
    cleanup();
    console.log('PASS Loader2 spinner while list is pending, removed when loaded');
  }
  mode = 'detail-failure';
  {
    const view = await openLibrary();
    fireEvent.click(view.getByRole('button', { name: 'Alpha片' }));
    await view.findByText('这份说明书暂时打不开，请重新选择或稍后重试。');
    cleanup();
    console.log('PASS detail failure message');
  }
  mode = 'race';
  {
    const view = await openLibrary();
    fireEvent.click(view.getByRole('button', { name: 'Alpha片' }));
    await waitFor(() => assert.ok(heldDetail));
    assert.ok(view.getByRole('status', { name: '正在打开说明书' }).querySelector('svg.animate-spin'));
    fireEvent.click(view.getByRole('button', { name: 'Beta片' }));
    await view.findByRole('heading', { name: 'Beta片' });
    await act(async () => { heldDetail!(); });
    assert.equal(view.queryByRole('heading', { name: 'Alpha片' }), null);
    assert.ok(view.getByRole('heading', { name: 'Beta片' }));
    cleanup();
    console.log('PASS late detail cannot replace current selection');
  }
  mode = 'available';
  queryString = new URLSearchParams({label_action:'search',q:'合成药'}).toString();
  for (const nextRole of ['member', 'admin']) {
    role = nextRole;
    const start = calls.length;
    const view = render(<Page />);
    await view.findByRole('table', {name:'说明书列表'});
    assert.equal((view.getByRole('textbox',{name:'搜索说明书'}) as HTMLInputElement).value,'合成药');
    await waitFor(() => assert.equal(calls.slice(start).filter(({url})=>url.pathname.endsWith('/label-library/labels'))
      .at(-1)?.url.searchParams.get('q'),'合成药'));
    assert.equal(view.queryByRole('tab',{name:'本院说明书'}), null);
    cleanup();
  }
  console.log('PASS scope search deep link seeds the label package query for members and administrators');
  queryString = new URLSearchParams({label_action:'confirm',q:'合成药'}).toString();
  for (const nextRole of ['member','admin']) {
    role = nextRole;
    const view = render(<Page />);
    await act(async () => {});
    assert.equal(!!view.queryByRole('tab',{name:'本院说明书'}), role === 'admin');
    const table = view.getByTestId('file-table');
    assert.equal(table.dataset.q,'合成药');
    assert.equal(table.dataset.type,role === 'admin' ? 'drug_label' : undefined);
    assert.equal(view.queryByTestId('upload-dialog'),null);
    cleanup();
  }
  console.log('PASS scope confirm deep link opens the drug-label file list only for administrators');
  queryString = new URLSearchParams({label_action:'upload',q:'合成药'}).toString();
  for (const [nextRole, scope] of [['viewer',undefined],['member','user'],['admin','system']] as const) {
    role = nextRole;
    const view = render(<Page />);
    await act(async () => {});
    const dialog = view.queryByTestId('upload-dialog');
    assert.equal(dialog?.dataset.scope, scope);
    assert.equal(dialog?.dataset.type,scope ? 'drug_label' : undefined);
    cleanup();
  }
  console.log('PASS scope upload deep link seeds the existing permissioned upload dialog');
  assert.ok(calls.every(({ method }) => method === 'GET'));
  console.log('PASS all browser requests are GET; 11 scenarios passed');
}

run().catch((error) => { console.error(error); process.exitCode = 1; });

/** Source rendering uses synthetic material and mocked read transport only. */
import assert from 'node:assert/strict';
import {afterEach, test} from 'node:test';
import React from 'react';
import {JSDOM} from 'jsdom';
const dom = new JSDOM('<html><body></body></html>', {url: 'http://localhost/'});
for (const [key, value] of Object.entries({window: dom.window, document: dom.window.document,
  navigator: dom.window.navigator, HTMLElement: dom.window.HTMLElement, Element: dom.window.Element,
  Node: dom.window.Node, MutationObserver: dom.window.MutationObserver, localStorage: dom.window.localStorage,
  React, IS_REACT_ACT_ENVIRONMENT: true})) Object.defineProperty(globalThis, key, {value, configurable: true, writable: true});
const reads: unknown[][] = [];
let pageContent: any = {units: []};
let pageContentsByView: Record<string, any> | null = null;
let pageFailure = false, imageFailure = false, detailFailure = false;
let detailText = '前文😀目标片段后文', unitText = '目标片段';
let detailOverride: Record<string, unknown> = {};
let supplementOverride: Record<string, unknown> = {};
let labelVersion = 'pkg-v1', labelFailure = false, labelOriginal = '说明书原文，完整后文';
let tableProjection: import('@/lib/api').TableSourceDisplay | undefined;
let tableDenied = false;
const api = require('@/lib/api'), apiId = require.resolve('@/lib/api');
require.cache[apiId] = {id: apiId, filename: apiId, loaded: true, exports: {...api,
  patientRecordPageImage: async (...args: unknown[]) => {reads.push(['image', ...args]); if (imageFailure) throw Error('read failed'); return 'blob:record-page';},
  getPatientRecordPageContent: async (...args: unknown[]) => {reads.push(['page', ...args]); if (pageFailure) throw Error('read failed'); return pageContentsByView?.[String(args[3] || 'reading')] || pageContent;},
  getPatientRecordSnapshotDetail: async (...args: unknown[]) => {
    reads.push(['his', ...args]);
    if (detailFailure) throw Error('denied');
    return {version_id: args[0], detail_id: args[1], parse_run_id: args[2], data_content: detailText, ...detailOverride};
  },
  getPatientRecordUnitExcerpt: async (...args: unknown[]) => {reads.push(['his-unit', ...args]); if (detailFailure) throw Error('denied'); return {text: unitText};},
  getTableReviewItem: async (...args: unknown[]) => {reads.push(['table', ...args]); if (tableDenied) throw Error('403');
    return {source_table: tableProjection};},
  getSupplementSource: async (...args: unknown[]) => {
    reads.push(['supplement', ...args]);
    return {general_run_id:args[0], source_ref:args[1], file_id:'f1',
      location:{sheet:'合成表',row:3}, start:10, end:18, excerpt:'前文目标片段后文', ...supplementOverride};
  },
  getSkillRunKnowledgeSourceMeta: async (...args: unknown[]) => {reads.push(['kb', ...args]); return {preview_supported: 'pdf'};},
  getLabelLibraryLabel: async (...args: unknown[]) => {reads.push(['label', ...args]); if (labelFailure) throw Error('403');
    return {label_id: 'test:1', package_version: labelVersion,
      sections: [{section:'用法用量', text:labelOriginal, items:[]}]};},
  getSkillRunKnowledgeSourceDownloadUrl: () => 'http://localhost/kb/download',
  userHeaders: () => ({'X-User-Id': 'synthetic'}),
}} as never;
globalThis.fetch = (async (url: string, init: RequestInit) => {
  assert.deepEqual(init.headers, {'X-User-Id': 'synthetic'});
  if (url.split('?')[0] === 'http://localhost/kb/citation-location') return Response.json({suggest_review:true,citation_location:null});
  assert.equal(url, 'http://localhost/kb/download');
  return new Response(new Blob(['synthetic PDF'], {type:'application/pdf'}));
}) as never;
const dynamicId = require.resolve('next/dynamic');
require.cache[dynamicId] = {id:dynamicId,filename:dynamicId,loaded:true,exports:{__esModule:true,
  default:()=>function PdfReader({initialPage}: {initialPage:number}) {return <div>PDF page {initialPage}</div>;}}} as never;
const {render, cleanup, screen, fireEvent, waitFor} = require('@testing-library/react');
const {SourcePanel, sourceIdentity, sourceLabel} = require('./SourcePanel') as typeof import('./SourcePanel');

test('same-page labels distinguish saved subranges inside the same physical span', () => {
  const receipt = (source_ref: string, start: number, end: number, excerpt_sha256?: string) => ({
    source_kind:'record', source_ref, version_id:'version', parse_run_id:'parse', page_no:218,
    checkpoint_locator_only:true, start, end, excerpt_sha256,
    physical_spans:[{unit_id:'same-unit', page_no:218, start:0, end:50}],
  });
  const first = receipt('receipt-a', 6, 12), alias = receipt('receipt-b', 6, 12);
  const second = receipt('receipt-c', 30, 41);
  const refs = {R1:first, R2:alias, R3:second};
  assert.equal(sourceIdentity(first, 'R1', refs), sourceIdentity(alias, 'R2', refs));
  assert.notEqual(sourceIdentity(first, 'R1', refs), sourceIdentity(second, 'R3', refs));
  assert.equal(sourceLabel(first, 'R1', refs), '病历原文 · 第218页 · 1');
  assert.equal(sourceLabel(refs.R2, 'R2', refs), '病历原文 · 第218页 · 1');
  assert.equal(sourceLabel(second, 'R3', refs), '病历原文 · 第218页 · 2');
  assert.equal(sourceLabel(first, 'R1', {R1:first, R2:refs.R2}), '病历原文 · 第218页');
  const hashOnly = {R1:receipt('receipt-d', 0, 0, 'a'.repeat(64)), R2:receipt('receipt-e', 0, 0, 'b'.repeat(64))};
  assert.notEqual(sourceIdentity(hashOnly.R1, 'R1', hashOnly), sourceIdentity(hashOnly.R2, 'R2', hashOnly));
});
const source = (extra: any = {}) => ({source_kind: 'record', version_id: 'v1', parse_run_id: 'frozen-parse', page_no: 2,
  unit_id: 'u1', quote: '目标片段', ...extra});
function panel(value: any) {return render(<SourcePanel id="R1" source={value} refs={{R1: value}} runId="run1" />);}
function pdfPage(units: Record<string, unknown>[], page = 2) {
  return {version_id:'v1', parse_run_id:'frozen-parse', page:{page_no:page, parse_run_id:'frozen-parse'},
    units:units.map(unit => ({page_no: page, ...unit}))};
}
afterEach(() => {cleanup(); reads.length = 0; pageContent = {units: []}; pageContentsByView = null; pageFailure = false; imageFailure = false; detailFailure = false; detailText = '前文😀目标片段后文';
  detailOverride = {}; supplementOverride = {}; unitText = '目标片段'; labelVersion = 'pkg-v1'; labelFailure = false; labelOriginal = '说明书原文，完整后文';
  tableProjection = undefined; tableDenied = false;});

test('package label opens its existing member-authorized owner, preserving product, version and section', async () => {
  panel({source_kind:'kb', source_ref:'src1-token', document_id:'label:pkg-v1:test:1',
    chunk_id:'test:1#用法用量', excerpt:'说明书原文'});
  await screen.findByText('，完整后文', {exact:false});
  assert.deepEqual(reads, [['label','test:1']]);
  assert.ok(document.querySelector('div.leading-7 mark'));
});

test('denied, changed-package and changed-text labels keep only the saved excerpt', async () => {
  const value = {source_kind:'kb', source_ref:'src1-token', document_id:'label:pkg-v1:test:1',
    chunk_id:'test:1#用法用量', excerpt:'说明书原文'};
  for (const failure of ['denied','version','text']) {
    labelFailure = failure === 'denied'; labelVersion = failure === 'version' ? 'pkg-v2' : 'pkg-v1';
    labelOriginal = failure === 'text' ? '与引用不符的文字' : '说明书原文，完整后文';
    panel(value); await screen.findByRole('status');
    assert.equal(screen.queryByText('与引用不符的文字'), null);
    assert.equal(document.querySelector('blockquote')?.textContent, '说明书原文');
    assert.equal(document.querySelector('mark'), null); cleanup();
  }
  assert.equal(reads.some(r => r[0] === 'kb'), false);
});

test('PDF original has a yellow unit box using the frozen parse and existing coordinate conversion', async () => {
  pageContent = pdfPage([{unit_id: 'u1', full_text:'目标片段', coordinates: {
    bbox: [100, 200, 400, 500], coordinate_space: 'mineru_normalized_1000',
    can_highlight: true, geometry: {display_width: 600, display_height: 800}}}]);
  panel(source());
  const box = await screen.findByTestId('source-unit-highlight');
  assert.equal(box.style.left, '10%'); assert.equal(box.style.top, '20%');
  assert.equal(box.style.width, '30%'); assert.equal(box.style.height, '30%');
  assert.deepEqual(reads, [['image', 'v1', 2], ['page', 'v1', 2, 'frozen-parse', 'all']]);
  assert.equal(screen.getByRole('link', {name: '放大整页（新窗口）'}).target, '_blank');
  assert.equal(screen.getByText('目标片段').tagName, 'MARK');
});

for (const subject of ['医嘱', '检验', '收费']) test(`PDF ${subject} citation finds its unit in all view when reading view omits it`, async () => {
  const quote = `${subject}合成原文`;
  const unit = {unit_id:'26:blocks:15', full_text:quote, coordinates:{
    bbox:[100,200,400,500], coordinate_space:'mineru_normalized_1000', can_highlight:true,
    geometry:{display_width:600,display_height:800}}};
  pageContentsByView = {reading:pdfPage([],26), all:pdfPage([unit],26)};
  panel(source({page_no:26,unit_id:unit.unit_id,quote}));
  const box = await screen.findByTestId('source-unit-highlight');
  assert.equal(box.style.left,'10%');assert.equal(box.style.top,'20%');
  assert.deepEqual(reads,[['image','v1',26],['page','v1',26,'frozen-parse','all']]);
  const original = screen.getByRole('img', {name:'病历原页 · 第26页'});
  Object.defineProperty(original,'naturalWidth',{value:1200,configurable:true});
  Object.defineProperty(original,'naturalHeight',{value:1600,configurable:true});
  fireEvent.load(original);
  await screen.findByTestId('source-zoom');
  assert.equal(screen.getByText(quote).tagName,'MARK');
});

test('missing geometry keeps the verified excerpt and the original page', async () => {
  pageContent = pdfPage([{unit_id: 'u1', full_text:'目标片段', coordinates: {can_highlight: false, bbox: [1, 2, 3, 4]}}]);
  panel(source());
  await screen.findByRole('img');
  assert.equal(screen.queryByTestId('source-unit-highlight'), null);
  await waitFor(() => assert.equal(screen.getByText('目标片段').tagName, 'MARK'));
});

test('coordinate read failure keeps the page; original read failure keeps the excerpt', async () => {
  pageFailure = true;
  panel(source()); await screen.findByRole('img');
  await screen.findByText('定位信息读取失败，以下保留原页和摘录。');
  cleanup(); imageFailure = true;
  panel(source()); await screen.findByText('原页读取失败，以下保留已保存的摘录。');
  assert.equal(screen.getByText('目标片段').tagName, 'BLOCKQUOTE');
});

test('PDF unit coordinates never mark a different file, parsed page, or quoted window', async () => {
  const unit = {unit_id:'u1', full_text:'保留目标片段前文', coordinates:{bbox:[100,200,400,500],
    coordinate_space:'mineru_normalized_1000', can_highlight:true, geometry:{display_width:600,display_height:800}}};
  for (const mismatch of ['file', 'parse', 'page', 'text', 'window', 'locator']) {
    pageContent = pdfPage([mismatch === 'text' ? {...unit, full_text:'内容不同'} : unit], mismatch === 'page' ? 3 : 2);
    if (mismatch === 'file') pageContent.version_id = 'other-file';
    if (mismatch === 'parse') pageContent.parse_run_id = 'other-parse';
    panel(source(mismatch === 'window' ? {start:0, end:2} : mismatch === 'locator' ? {locator:{version_id:'other-file'}} : {}));
    await screen.findByText('这段摘录无法定位到原文中的唯一位置。');
    assert.ok(await screen.findByRole('img', {name:'病历原页 · 第2页'}));
    assert.equal(screen.queryByTestId('source-unit-highlight'), null);
    assert.equal(document.querySelector('mark'), null);
    cleanup();
  }
});

test('HIS data_content highlights absolute mapped offsets, including Unicode and multiple excerpts', async () => {
  panel(source({page_no: undefined, source_kind: 'mda_medcase', quote: '目标片段\n后文',
    original_locations: [{locator: {kind: 'snapshot_detail', version_id: 'v1', parse_run_id: 'frozen-parse', detail_id: 'd1'}, start: 3, end: 7},
      {locator: {kind: 'snapshot_detail', version_id: 'v1', detail_id: 'd2'}, start: 7, end: 9}]}));
  await waitFor(() => assert.deepEqual([...document.querySelectorAll('div.leading-7 mark')].map((m: any) => m.textContent), ['目标片段', '后文']));
  assert.deepEqual(reads.filter(r => r[0] === 'his'), [['his', 'v1', 'd1', 'frozen-parse'], ['his', 'v1', 'd2', 'frozen-parse']]);
});

test('HIS unit offsets add the detail offset and source failures retain the quote', async () => {
  panel(source({page_no: undefined, start: 1, end: 5,
    locator: {kind: 'snapshot_detail', version_id: 'v1', detail_id: 'd1', detail_start: 2, start: 0, end: 7}}));
  await waitFor(() => assert.equal(document.querySelector('div.leading-7 mark')?.textContent, '目标片段'));
  cleanup(); detailFailure = true;
  panel(source({locator: {kind: 'snapshot_detail', detail_id: 'd1'}}));
  await screen.findByText('原记录读取失败，以下保留已保存的摘录。');
  assert.equal(screen.getByText('目标片段').tagName, 'BLOCKQUOTE');
});

test('HIS highlights just the unique quote inside a saved window and never searches outside a mismatched window', async () => {
  const value = (start: number, end: number) => source({page_no:undefined, quote:'目标片段',
    original_locations:[{locator:{kind:'snapshot_detail',detail_id:'d1'},start,end}]});
  panel(value(1, 8));
  await waitFor(() => assert.equal(document.querySelector('div.leading-7 mark')?.textContent, '目标片段'));
  cleanup();
  for (const [range, metadata] of [[[7, 9],{}], [[1, 8],{version_id:'other-file'}], [[1, 8],{detail_id:'other-detail'}]] as const) {
    detailOverride = metadata;
    panel(value(range[0], range[1]));
    await screen.findByText('这段摘录无法定位到原文中的唯一位置。');
    assert.equal(document.querySelector('mark'), null);
    assert.equal(document.querySelector('blockquote')?.textContent, '目标片段');
    cleanup();
  }
});

test('compact HIS citation requests just its frozen unit-relative slice and does not fall back', async () => {
  const value = source({page_no: undefined, quote: undefined, start: 1, end: 5, representation: 'full_text',
    checkpoint_locator_only: true, excerpt_sha256: 'b'.repeat(64),
    locator: {kind: 'snapshot_detail', version_id: 'v1', detail_id: 'd1', detail_start: 200}});
  panel(value);
  await waitFor(() => assert.equal(reads.length, 1));
  assert.deepEqual(reads, [['his-unit', 'v1', 'u1', 'frozen-parse', 1, 5, 'b'.repeat(64)]]);
  await screen.findByText('目标片段');
  assert.equal(screen.getByText('目标片段').tagName, 'MARK');
  cleanup(); detailFailure = true;
  panel(value);
  await screen.findByRole('status');
  assert.equal(reads.some(r => r[0] === 'his'), false);
  assert.equal(screen.queryByText('目标片段'), null);
});

for (const subject of ['用药医嘱', '检验项目', '收费项目']) test(`compact HIS ${subject} renders its heading and field list`, async () => {
  unitText = `## ${subject}\n\n- 项目代码：示例\n- 项目名称：合成项目`;
  panel(source({page_no: undefined, quote: undefined, start: 2, end: 2 + Array.from(unitText).length,
    representation: 'full_text', checkpoint_locator_only: true, excerpt_sha256: 'c'.repeat(64),
    locator: {kind: 'snapshot_detail', detail_id: 'd1', detail_start: 200}}));

  await screen.findByRole('heading', {name: subject, level: 2});
  assert.deepEqual(screen.getAllByRole('listitem').map((item: HTMLElement) => item.textContent),
    ['项目代码：示例', '项目名称：合成项目']);
  assert.equal(document.body.textContent?.includes(`## ${subject}`), false);
  assert.equal(document.body.textContent?.includes('- 项目代码'), false);
  assert.deepEqual(reads, [['his-unit', 'v1', 'u1', 'frozen-parse', 2, 2 + Array.from(unitText).length, 'c'.repeat(64)]]);
});

test('compact HIS Markdown keeps external labels and HTML inert', async () => {
  unitText = '## 检验项目\n\n- [资料说明](https://example.invalid/link)\n- ![原文图注](https://example.invalid/image.png)\n- <img src="https://example.invalid/raw.png">';
  panel(source({page_no: undefined, quote: undefined, start: 0, end: Array.from(unitText).length,
    representation: 'full_text', checkpoint_locator_only: true, excerpt_sha256: 'd'.repeat(64),
    locator: {kind: 'snapshot_detail', detail_id: 'd1'}}));

  await screen.findByRole('heading', {name: '检验项目', level: 2});
  assert.ok(screen.getByText('资料说明'));
  assert.ok(screen.getByText('原文图注'));
  assert.ok(screen.getByText('<img src="https://example.invalid/raw.png">'));
  assert.equal(document.querySelector('a, img'), null);
});

function frozenTable() {
  return {
    file_id:'table-file', file_hash:'verified-frozen-hash', sheet: '合成表', header_rows: [1, 2],
    columns: [
      {column: 'A', field: 'column_B', levels: [{text:'实际记录', anchor:'A1'}, {text:'频次', anchor:'A2'}]},
      {column: 'B', field: 'column_A', levels: [{text:'实际记录', anchor:'A1'}, {text:'频次', anchor:'B2'}]},
      {column: 'C', field: '备注', levels: [{text:'备注', anchor:'C1'}, {text:'备注', anchor:'C1'}]},
    ],
    rows: [{row: 3, reference_text:'column_B：0；column_A：0；备注：', cells: [
      {column:'A', coordinate:'A3', anchor:'A3', text:'0', value:'0', cell_ref:'c1'},
      {column:'B', coordinate:'B3', anchor:'B3', text:'0', value:'0', cell_ref:'c2'},
      {column:'C', coordinate:'C3', anchor:'C3', text:'', value:'', cell_ref:'c3'},
    ]}],
  };
}
const tableRef = {file_id:'table-file', file_hash:'verified-frozen-hash', sheet:'合成表', row_indices:[3]};

test('table shows verified headers, merge spans and physical order, including duplicate names, zero and blank', async () => {
  tableProjection = frozenTable();
  panel({source_kind: 'table_object', row: 3, table_ref: tableRef, location:{sheet:'合成表',row:3},
    source_ref:'sourced-row', file_id:'table-file',
    column_name: 'column_A', cell_ref: 'c2', fields: {'column_A': '0', 'column_B': '0'}, quote: '0'});
  const table = await screen.findByRole('table', {name:'表格原行'}) as HTMLTableElement;
  const cells = [...table.querySelectorAll('td')];
  assert.deepEqual(cells.map(c => c.textContent), ['0', '0', '']);
  assert.equal(table.querySelector('th[colspan="2"]')?.textContent, '实际记录');
  assert.equal(table.querySelector('th[rowspan="2"]')?.textContent, '备注');
  assert.match(table.textContent || '', /频次A 列频次B 列/);
  assert.doesNotMatch(table.textContent || '', /column_/);
  assert.deepEqual(cells.map(c => c.classList.contains('bg-yellow-200')), [false, true, false]);
  assert.deepEqual(reads, [['table', 'run1', 'current', true]]);
});

test('denied, missing or mismatched table identity only keeps the saved row location and plain excerpt', async () => {
  const value = {source_kind: 'table_object', parent_run_id: 'parent', item_index: 4, row: 3,
    table_ref: tableRef, fields: {column_A:'不得冒用的值'}, quote: '合成摘录 > 5'};
  for (const outcome of ['denied','missing','sheet','file','hash','missing-sheet', 'row']) {
    tableDenied = outcome === 'denied';
    tableProjection = outcome === 'missing' ? undefined : {...frozenTable(),
      ...(outcome === 'sheet' && {sheet:'其他表'}), ...(outcome === 'file' && {file_id:'其他文件'}),
      ...(outcome === 'hash' && {file_hash:'另一个版本'})};
    panel({...value, ...(outcome === 'missing-sheet' && {table_ref:{...tableRef,sheet:undefined}}),
      ...(outcome === 'row' && {location:{row:4,sheet:'合成表'}})});
    await screen.findByText(outcome === 'denied' ? '原表暂时无法读取。' : outcome === 'missing'
      ? '这份原表没有可核对的表头。' : '这段摘录未能与原表对应。');
    assert.equal(screen.queryByRole('table'), null);
    assert.ok(screen.getByText('合成摘录 > 5'));
    assert.equal(screen.queryByText(/不得冒用/), null);
    assert.equal(document.querySelector('mark'), null);
    cleanup();
  }
  assert.deepEqual(reads, Array.from({length:7}, () => ['table', 'parent', 4, true]));
});

test('worksheet preserves an authorized original row without marking unchecked text or a conflicting cell alias', async () => {
  tableProjection = frozenTable();
  const value = {source_kind:'table_object', table_ref:tableRef, row:3, column_name:'column_A', cell_ref:'c2', quote:'0'};
  for (const candidate of [{...value, quote:'不一致'}, {...value, cell_ref:'c1'}, {...value, quote:undefined},
    {...value, column_name:'对象原文', cell_ref:undefined, quote:'原表没有的文字'}]) {
    panel(candidate);
    const table = await screen.findByRole('table', {name:'表格原行'}) as HTMLTableElement;
    assert.deepEqual(Array.from(table.querySelectorAll('td'), cell => cell.textContent), ['0', '0', '']);
    assert.equal(document.querySelector('.bg-yellow-200, mark'), null);
    assert.ok(screen.getByText('这段摘录无法定位到原文中的唯一位置。'));
    cleanup();
  }
  panel({...value, column_name:'对象原文', cell_ref:undefined, quote:'column_A：0'});
  const table = await screen.findByRole('table', {name:'表格原行'}) as HTMLTableElement;
  assert.equal(table.querySelector('tbody tr')?.classList.contains('bg-yellow-200'), true);
});

test('PDF row requires the frozen page, same unit, explicit header and matching row scope', async () => {
  const cells = (header: boolean, ...values: string[]) => values.map(text => ({
    text, header, row_span: 1, col_span: 1, state: 'text',
  }));
  const value = source({representation:'table_text', row_no:1, quote:'😀样本 0', start:6, end:11});
  pageContent = pdfPage([{
    unit_id:'u1', table_rows:[cells(true,'项目','数值'), cells(false,'😀样本','0')], raw_table_text:'项目 数值\n😀样本 0',
    coordinates:{bbox:[100,200,400,500], coordinate_space:'mineru_normalized_1000',
      can_highlight:true, geometry:{display_width:600,display_height:800}},
  }]);
  panel(value);
  const table = await screen.findByRole('table', {name:'第 2 行原文'}) as HTMLTableElement;
  assert.deepEqual(Array.from(table.querySelectorAll('th'), cell => cell.textContent), ['项目','数值']);
  assert.equal(table.querySelector('tbody tr')?.classList.contains('bg-yellow-200'), true);
  assert.deepEqual(table.querySelectorAll('td').length, 2);
  assert.equal(screen.queryByTestId('source-unit-highlight'), null);
  cleanup();
  panel({...value, quote:'😀样本'});
  const excerptTable = await screen.findByRole('table', {name:'第 2 行原文'}) as HTMLTableElement;
  assert.equal(excerptTable.querySelector('mark')?.textContent, '😀样本');
  assert.equal(excerptTable.querySelector('tbody tr.bg-yellow-200'), null);
  cleanup();
  panel({...value, quote:'😀样本', start:10, end:11});
  await screen.findByText('这次没有能核对的表头或原句位置。');
  assert.equal(screen.queryByRole('table'), null);
  assert.ok(screen.getByText('😀样本'));
  assert.equal(document.querySelector('mark'), null);
  cleanup();
  pageContent.units[0].table_rows[0] = cells(false,'项目','数值');
  panel(value);
  await screen.findByText('这次没有能核对的表头或原句位置。');
  assert.equal(screen.queryByRole('table'), null);
  assert.ok(screen.getByText('😀样本 0'));
});

test('HIS unique wording is highlighted once and repeated wording retains the stored excerpt', async () => {
  const value = source({page_no:undefined, quote:'目标片段', locator:{kind:'snapshot_detail', detail_id:'id'}});
  panel(value);
  await waitFor(() => assert.equal(document.querySelector('div.leading-7 mark')?.textContent, '目标片段'));
  assert.equal(document.querySelector('blockquote'), null);
  cleanup();
  detailText = '目标片段与目标片段';
  panel(value);
  await screen.findByText('这段摘录无法定位到原文中的唯一位置。');
  assert.equal(document.querySelector('div.leading-7 mark'), null);
  assert.equal(document.querySelector('blockquote')?.textContent, '目标片段');
  assert.equal(document.querySelector('blockquote mark'), null);
});

test('KB opens the corresponding PDF page through the existing viewer without marking an unchecked location', async () => {
  panel({source_kind: 'receipt', document_id: 'doc', source_ref: 'kb-ref', document_name: '指南.pdf', page_no: 7, quote: '指南原文'});
  await screen.findByText('PDF page 7');
  assert.deepEqual(reads, [['kb', 'run1', 'kb-ref']]);
  assert.equal(screen.getByText('指南原文').tagName, 'BLOCKQUOTE');
  assert.equal(screen.queryByRole('button', {name:'打开对应页'}), null);
});

test('supplements highlight verified originals; local rules and decision catalog excerpts stay readable', async () => {
  panel({source_kind: 'supplement', file_id: 'f1', source_ref: 'sup-ref', quote: '目标片段',
    location:{sheet:'合成表',row:3}, start:11, end:17});
  await waitFor(() => assert.equal(document.querySelector('div.leading-7 mark')?.textContent, '目标片段'));
  assert.deepEqual(reads, [['supplement', 'run1', 'sup-ref']]);
  cleanup();
  panel({source_kind: 'skill_rule', rule_id: 'local', quote: '本院规则原文'});
  assert.equal(screen.getByText('本院规则原文').tagName, 'BLOCKQUOTE');
  cleanup();
  panel({source_kind: 'run_input', excerpt: '规则包完整出处目录中的原文'});
  assert.equal(screen.getByText('规则包完整出处目录中的原文').tagName, 'BLOCKQUOTE');
});

test('supplement original only marks matching frozen file and position', async () => {
  const value = {source_kind:'supplement', file_id:'f1', source_ref:'sup-ref', quote:'目标片段',
    location:{sheet:'合成表',row:3}, start:11, end:17};
  for (const response of [{file_id:'other'}, {location:{sheet:'other',row:3}}, {location:{sheet:'合成表',row:4}}]) {
    supplementOverride = response;
    panel(value);
    await screen.findByText('这段摘录的位置未能与补充资料对应。');
    assert.equal(document.querySelector('mark'), null);
    assert.equal(screen.getByText('目标片段').tagName,'BLOCKQUOTE');
    cleanup();
  }
});

test("zoom region covers the cited boxes, is at least 30% wide and stays on the page", () => {
  const { zoomRegion } = require("./SourcePanel");
  assert.equal(zoomRegion([]), null);
  const r = zoomRegion([[10, 20, 5, 2], [12, 24, 6, 2]]);
  assert.ok(r.x <= 10 && r.x + r.w >= 18 && r.y <= 20 && r.y + r.h >= 26);
  assert.ok(r.w >= 30 - 1e-9);
  const edge = zoomRegion([[95, 97, 5, 3]]);
  assert.ok(edge.x >= 0 && edge.x + edge.w <= 100 + 1e-9 && edge.y + edge.h <= 100 + 1e-9);
});

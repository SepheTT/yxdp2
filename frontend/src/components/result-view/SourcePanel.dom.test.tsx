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
let labelVersion = 'pkg-v1', labelFailure = false, labelOriginal = '说明书原文，完整后文';
const api = require('@/lib/api'), apiId = require.resolve('@/lib/api');
require.cache[apiId] = {id: apiId, filename: apiId, loaded: true, exports: {...api,
  patientRecordPageImage: async (...args: unknown[]) => {reads.push(['image', ...args]); if (imageFailure) throw Error('read failed'); return 'blob:record-page';},
  getPatientRecordPageContent: async (...args: unknown[]) => {reads.push(['page', ...args]); if (pageFailure) throw Error('read failed'); return pageContentsByView?.[String(args[3] || 'reading')] || pageContent;},
  getPatientRecordSnapshotDetail: async (...args: unknown[]) => {reads.push(['his', ...args]); if (detailFailure) throw Error('denied'); return {data_content: detailText};},
  getPatientRecordUnitExcerpt: async (...args: unknown[]) => {reads.push(['his-unit', ...args]); if (detailFailure) throw Error('denied'); return {text: unitText};},
  getTableReviewItem: async (...args: unknown[]) => {reads.push(['table', ...args]); return {rows: [{row: 3, fields: {'药品': '合成药', '剂量': '5mg'}}]};},
  getSupplementSource: async (...args: unknown[]) => {reads.push(['supplement', ...args]); return {excerpt: '前文目标片段后文'};},
  getSkillRunKnowledgeSourceMeta: async (...args: unknown[]) => {reads.push(['kb', ...args]); return {preview_supported: 'pdf'};},
  getLabelLibraryLabel: async (...args: unknown[]) => {reads.push(['label', ...args]); if (labelFailure) throw Error('403');
    return {label_id: 'test:1', package_version: labelVersion,
      sections: [{section:'用法用量', text:labelOriginal, items:[]}]};},
  getSkillRunKnowledgeSourceDownloadUrl: () => 'http://localhost/kb-download',
  userHeaders: () => ({'X-User-Id': 'synthetic'}),
}} as never;
globalThis.fetch = (async (url: string, init: RequestInit) => {
  assert.equal(url, 'http://localhost/kb-download');
  assert.deepEqual(init.headers, {'X-User-Id': 'synthetic'});
  return {ok: true, blob: async () => new Blob(['synthetic PDF'], {type: 'application/pdf'})};
}) as never;
const {render, cleanup, screen, fireEvent, waitFor} = require('@testing-library/react');
const {SourcePanel} = require('./SourcePanel');
const source = (extra: any = {}) => ({source_kind: 'record', version_id: 'v1', parse_run_id: 'frozen-parse', page_no: 2,
  unit_id: 'u1', quote: '目标片段', ...extra});
function panel(value: any) {return render(<SourcePanel id="R1" source={value} refs={{R1: value}} runId="run1" />);}
afterEach(() => {cleanup(); reads.length = 0; pageContent = {units: []}; pageContentsByView = null; pageFailure = false; imageFailure = false; detailFailure = false; detailText = '前文😀目标片段后文';
  unitText = '目标片段'; labelVersion = 'pkg-v1'; labelFailure = false; labelOriginal = '说明书原文，完整后文';});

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
    assert.equal(document.querySelector('blockquote mark')?.textContent, '说明书原文'); cleanup();
  }
  assert.equal(reads.some(r => r[0] === 'kb'), false);
});

test('PDF original has a yellow unit box using the frozen parse and existing coordinate conversion', async () => {
  pageContent.units = [{unit_id: 'u1', coordinates: {bbox: [100, 200, 400, 500], coordinate_space: 'mineru_normalized_1000',
    can_highlight: true, geometry: {display_width: 600, display_height: 800}}}];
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
  pageContentsByView = {reading:{units:[]}, all:{units:[unit]}};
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

test('missing or unusable geometry falls back to the page and highlighted excerpt', async () => {
  pageContent.units = [{unit_id: 'u1', coordinates: {can_highlight: false, bbox: [1, 2, 3, 4]}}];
  panel(source());
  await screen.findByRole('img');
  assert.equal(screen.queryByTestId('source-unit-highlight'), null);
  assert.equal(screen.getByText('目标片段').tagName, 'MARK');
});

test('coordinate read failure keeps the page; original read failure keeps the excerpt', async () => {
  pageFailure = true;
  panel(source()); await screen.findByRole('img');
  await screen.findByText('定位信息读取失败，以下保留原页和摘录。');
  cleanup(); imageFailure = true;
  panel(source()); await screen.findByText('原页读取失败，以下保留已保存的摘录。');
  assert.equal(screen.getByText('目标片段').tagName, 'MARK');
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
  assert.equal(screen.getByText('目标片段').tagName, 'MARK');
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

test('table shows every column and only the identified cell is yellow when values repeat', () => {
  panel({source_kind: 'table_object', row: 2, column_name: '备注', cell_ref: 'c2', fields: {'药品': '同值', '备注': '同值'}, quote: '同值'});
  const cells = [...screen.getByRole('table').querySelectorAll('td')] as HTMLTableCellElement[];
  assert.deepEqual(cells.map(c => c.textContent), ['同值', '同值']);
  assert.equal(cells[0].className.includes('bg-yellow-200'), false);
  assert.equal(cells[1].className.includes('bg-yellow-200'), true);
});

test('table without cell identity highlights only the excerpt; frozen rows can use the existing item endpoint', async () => {
  panel({source_kind: 'table_object', parent_run_id: 'parent', item_index: 4, row: 3, quote: '合成药'});
  const table = await screen.findByRole('table', {name: '原表第3行'});
  assert.deepEqual(reads, [['table', 'parent', 4]]);
  assert.equal(table.querySelectorAll('td.bg-yellow-200').length, 0);
});

test('KB opens the corresponding PDF page through the existing viewer and keeps excerpt highlighting', async () => {
  panel({source_kind: 'receipt', document_id: 'doc', source_ref: 'kb-ref', document_name: '指南.pdf', page_no: 7, quote: '指南原文'});
  fireEvent.click(screen.getByRole('button', {name: '打开对应页'}));
  await waitFor(() => assert.match(document.querySelector('iframe')?.src || '', /#page=7&view=FitH$/));
  assert.deepEqual(reads, [['kb', 'run1', 'kb-ref']]);
  assert.equal(screen.getByText('指南原文').tagName, 'MARK');
});

test('supplements, local rules and decision catalog excerpts stay readable and highlighted', async () => {
  panel({source_kind: 'supplement', file_id: 'f1', source_ref: 'sup-ref', quote: '目标片段'});
  await waitFor(() => assert.equal(document.querySelector('div.leading-7 mark')?.textContent, '目标片段'));
  assert.deepEqual(reads, [['supplement', 'run1', 'sup-ref']]);
  cleanup();
  panel({source_kind: 'skill_rule', rule_id: 'local', quote: '本院规则原文'});
  assert.equal(screen.getByText('本院规则原文').tagName, 'MARK');
  cleanup();
  panel({source_kind: 'run_input', excerpt: '规则包完整出处目录中的原文'});
  assert.equal(screen.getByText('规则包完整出处目录中的原文').tagName, 'MARK');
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

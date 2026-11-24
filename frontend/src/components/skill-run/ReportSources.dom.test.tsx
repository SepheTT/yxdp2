import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<html><body></body></html>');
for (const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Node:dom.window.Node})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
const { render,cleanup } = require('@testing-library/react');
const { ReportSources, originalSourceLinks } = require('./ReportSources');
const { citationLocationLabel } = require('@/lib/patient-record-location');
const view=render(<ReportSources encounterRef={{encounter_id:'internal-uuid',version_id:'frozen-version'}} sources={[
  {source_ref:'private-source',excerpt:'synthetic source text',page_no:8,unit_id:'u',start:0,end:30,
   physical_spans:[{unit_id:'table-a',chunk_start:0,chunk_end:10},{unit_id:'table-b',chunk_start:10,chunk_end:30}]},
  {source_ref:'unknown',excerpt:'unlocated table | a | b | c',source_kind:'unlocated',record_evidence_status:'unverified'}]} />);
assert.equal(view.container.querySelectorAll('a').length,1);
assert.equal(view.container.querySelector('a')?.getAttribute('href'),'/patient-records/internal-uuid?version=frozen-version&page=8');
assert.match(view.container.textContent || '',/synthetic source text/);
assert.match(view.container.textContent || '',/位置未核实/);
assert.equal(view.container.textContent?.includes('private-source'),false);
assert.equal(view.container.textContent?.includes('internal-uuid'),false);
cleanup();console.log('Source disclosure: page links, preserved excerpt and hidden internal IDs passed');

const pdfSource = {source_ref:'pdf-row',source_kind:'pdf',excerpt:'合成收费项目 | 2 | 30',
  page_no:8,row_no:0,unit_id:'actual-table',representation:'table_text',start:12,end:28,
  physical_spans:[{unit_id:'unrelated-table',chunk_start:0,chunk_end:40}]};
const pdfView=render(<ReportSources encounterRef={{encounter_id:'internal-uuid',version_id:'frozen-version'}} sources={[pdfSource]} />);
assert.match(pdfView.container.textContent || '',/第 8 页第 1 行/);
assert.doesNotMatch(pdfView.container.textContent || '',/院内明细|单元格|高亮|table_text|actual-table/);
assert.equal(pdfView.container.querySelectorAll('a').length,1);
const pdfLink=new URL(pdfView.container.querySelector('a')!.getAttribute('href')!,'http://local');
assert.deepEqual(Object.fromEntries(pdfLink.searchParams),{version:'frozen-version',page:'8'});
assert.match(pdfView.container.querySelector('a')!.textContent || '',/^查看原页 · 第 8 页$/);
cleanup();
const frozenRef = {encounter_id:'internal-uuid', version_id:'frozen-version'};
assert.deepEqual(originalSourceLinks({...pdfSource, version_id:'foreign-version'}, frozenRef), []);
assert.deepEqual(originalSourceLinks({...pdfSource, page_no:null}, frozenRef), []);
for (const document_name of ['合成用药项目','合成收费项目','合成检验项目']) {
  assert.equal(citationLocationLabel({...pdfSource,document_name,row_no:4}),'第 8 页第 5 行');
}
for (const row_no of [null,undefined,-1,0.5,NaN]) {
  assert.equal(citationLocationLabel({...pdfSource,row_no}),'第 8 页');
}
assert.equal(citationLocationLabel({...pdfSource,unit_id:undefined}),'第 8 页');
assert.equal(citationLocationLabel({...pdfSource,representation:undefined}),'第 8 页');
assert.equal(citationLocationLabel({...pdfSource,page_no:null}),'位置未核实');
assert.equal(citationLocationLabel({...pdfSource,source_kind:undefined}),'第 8 页第 1 行');
const hisLocator={kind:'snapshot_detail',version_id:'his-version',unit_id:'his-unit',detail_id:'his-detail',detail_start:20,detail_end:30};
assert.equal(citationLocationLabel({locator:hisLocator,source_date:'2026-01-02',row_no:0}),'院内明细 · 2026-01-02');
assert.equal(citationLocationLabel({...pdfSource,locator:hisLocator}),'第 8 页第 1 行');
const hisLink=originalSourceLinks({source_ref:'his',excerpt:'合成院内明细',source_kind:'mda_medcase',locator:hisLocator,start:0,end:4},
  {encounter_id:'internal-uuid',version_id:'latest'})[0];
assert.equal(hisLink.url,'/patient-records/internal-uuid?version=his-version&detail=his-detail&unit=his-unit');
assert.match(hisLink.label,/^查看原文 · 院内明细$/);
const mislocatedHisLink=originalSourceLinks({source_ref:'his',excerpt:'合成院内明细',source_kind:'mda_medcase',
  locator:hisLocator,start:30,end:40}, {encounter_id:'internal-uuid',version_id:'latest'})[0];
assert.equal(mislocatedHisLink.url,hisLink.url);
console.log('PDF report links open the frozen page without a unit; HIS retains the original record location');

import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<html><body></body></html>');
for (const [key,value] of Object.entries({window:dom.window,document:dom.window.document,navigator:dom.window.navigator,HTMLElement:dom.window.HTMLElement,Node:dom.window.Node})) Object.defineProperty(globalThis,key,{value,configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
const { render,cleanup } = require('@testing-library/react');
const { ReportSources } = require('./ReportSources');
const view=render(<ReportSources encounterRef={{encounter_id:'internal-uuid',version_id:'frozen-version'}} sources={[
  {source_ref:'private-source',excerpt:'synthetic source text',page_no:8,unit_id:'u',start:0,end:30,
   physical_spans:[{unit_id:'table-a',chunk_start:0,chunk_end:10},{unit_id:'table-b',chunk_start:10,chunk_end:30}]},
  {source_ref:'unknown',excerpt:'unlocated table | a | b | c',source_kind:'unlocated',record_evidence_status:'unverified'}]} />);
assert.equal(view.container.querySelectorAll('a').length,2);
assert.equal(view.container.querySelector('a')?.getAttribute('href'),'/patient-records/internal-uuid?version=frozen-version&page=8&unit=table-a');
assert.match(view.container.textContent || '',/synthetic source text/);
assert.match(view.container.textContent || '',/位置未核实/);
assert.equal(view.container.textContent?.includes('private-source'),false);
assert.equal(view.container.textContent?.includes('internal-uuid'),false);
cleanup();console.log('Source disclosure: page links, physical spans, preserved excerpt and hidden internal IDs passed');

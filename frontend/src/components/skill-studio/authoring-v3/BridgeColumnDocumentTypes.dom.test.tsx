import assert from 'node:assert/strict';
import {afterEach, test} from 'node:test';
import React, {useState} from 'react';
import {JSDOM} from 'jsdom';
import type {AuthoringBridge} from '@/lib/api';

const dom = new JSDOM('<!doctype html><html><body></body></html>');
for (const key of ['window', 'document', 'navigator', 'HTMLElement', 'Element', 'Node', 'MutationObserver', 'Event', 'MouseEvent'] as const) {
  Object.defineProperty(globalThis, key, {value:dom.window[key], configurable:true});
}
Object.assign(globalThis, {React, IS_REACT_ACT_ENVIRONMENT:true});
const {render, screen, fireEvent, cleanup} = require('@testing-library/react') as typeof import('@testing-library/react');
const {BridgeColumnDocumentTypes, bridgeColumnDocumentTypeError} = require('./BridgeColumnDocumentTypes') as typeof import('./BridgeColumnDocumentTypes');
afterEach(cleanup);

const data: Pick<AuthoringBridge, 'sources'|'narrative_scope'> = {
  sources: [
    {id:'pdf', label:'上传病历', unit_label:'记录', target_supported:true, source_kind:'pdf'},
    {id:'his', label:'院内记录', unit_label:'记录', target_supported:true},
  ],
  narrative_scope: {
    document_types:['入院记录', '超声报告'],
    pdf_document_types:['入院记录', '手术记录', '麻醉记录', '麻醉小结'],
  },
};

function Harness({sourceId, initial, onChange}: {sourceId: string|null; initial?: string[]; onChange: (value: string[]|undefined)=>void}) {
  const [value, setValue] = useState(initial);
  return <BridgeColumnDocumentTypes data={data} sourceId={sourceId} value={value} onChange={next=>{
    setValue(next);
    onChange(next);
  }}/>;
}

function checkbox(name: string) {
  return screen.getByRole('checkbox', {name}) as HTMLInputElement;
}

test('PDF author can add exact document types and return to the unchanged default', ()=>{
  const changes: (string[]|undefined)[] = [];
  render(<Harness sourceId="pdf" onChange={next=>changes.push(next)}/>);
  assert.equal(checkbox('入院记录').checked, true);
  assert.equal(checkbox('手术记录').checked, false);
  assert.equal(checkbox('麻醉记录').checked, false);
  assert.equal(checkbox('麻醉小结').checked, false);
  assert.equal(screen.queryByRole('checkbox', {name:'超声报告'}), null);
  fireEvent.click(checkbox('手术记录'));
  fireEvent.click(checkbox('入院记录'));
  fireEvent.click(checkbox('麻醉记录'));
  assert.deepEqual(changes, [['入院记录', '手术记录'], ['手术记录'], ['手术记录', '麻醉记录']]);
  fireEvent.click(screen.getByRole('button', {name:'使用默认范围'}));
  assert.equal(changes.at(-1), undefined);
  assert.equal(checkbox('手术记录').checked, false);
});

test('HIS limits fresh selections and explains when a prior PDF choice is unavailable', ()=>{
  const changes: (string[]|undefined)[] = [];
  const {rerender} = render(<Harness sourceId="pdf" initial={['入院记录', '手术记录']} onChange={next=>changes.push(next)}/>);
  rerender(<Harness sourceId="his" onChange={next=>changes.push(next)}/>);
  assert.match(screen.getByText(/院内系统导入的病历/).textContent!, /手术记录、麻醉记录、麻醉小结/);
  const unavailable = checkbox('手术记录（当前来源不可用）');
  assert.equal(unavailable.checked, true);
  assert.equal(screen.queryByRole('checkbox', {name:'麻醉记录'}), null);
  assert.match(bridgeColumnDocumentTypeError(data, 'his', ['手术记录'])!, /手术记录/);
  fireEvent.click(unavailable);
  assert.deepEqual(changes, [['入院记录']]);
  assert.equal(screen.queryByRole('checkbox', {name:'手术记录（当前来源不可用）'}), null);
  assert.equal(bridgeColumnDocumentTypeError(data, 'his', ['入院记录']), null);
  assert.match(bridgeColumnDocumentTypeError(data, 'his', [])!, /至少一种/);
});

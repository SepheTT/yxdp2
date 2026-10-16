import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<html><body></body></html>', {url:'http://localhost/'});
for(const key of ['window','document','navigator','HTMLElement','Element','Node','MutationObserver'] as const) Object.defineProperty(globalThis,key,{value:dom.window[key],configurable:true});
Object.assign(globalThis,{React,IS_REACT_ACT_ENVIRONMENT:true});
const {render,cleanup}=require('@testing-library/react');
const {PatientRecordReport}=require('./PatientRecordReport');
const report:any={record_evidence_status:'verified',basis_status:'verified',clinical_review_status:'pending_pharmacist_review',encounter_ref:{encounter_id:'e',version_id:'v'},facts:[],issues:[],gaps:[],ledger_status:'complete',ledger:[
{entry_id:'a',name:'问题条目',source_role:'order',verdict:'issue:x',reason:'发现问题'},
{entry_id:'b',name:'需核对条目',source_role:'order',verdict:'class_confirmation_required',reason:'需人工'},
{entry_id:'c',name:'没查成条目',source_role:'order',verdict:'not_checked',reason:'没有结果'},
{entry_id:'d',name:'正常条目不展开',source_role:'order',verdict:'no_concern',reason:'正常'},
{entry_id:'e',name:'范围外条目不展开',source_role:'order',verdict:'not_applicable',reason:'不适用'}]};
const view=render(<PatientRecordReport report={report}/>);
assert.ok(view.getByText('问题条目'));assert.ok(view.getByText('需核对条目'));assert.ok(view.getByText('没查成条目'));
assert.ok(view.getByText('未见可疑（1）'));assert.ok(view.getByText('不适用（1）'));
assert.equal(view.queryByText('正常条目不展开'),null);assert.equal(view.queryByText('范围外条目不展开'),null);
assert.ok(view.getByRole('table',{name:'没查成'}));cleanup();console.log('病历台账只展开问题、人工和没查成条目 passed');

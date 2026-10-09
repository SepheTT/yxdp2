import assert from 'node:assert/strict';
import { test } from 'node:test';
import { JSDOM } from 'jsdom';
import { acceptWorkflowReturnResponse, restoreWorkflowReturn } from './workflow-return-adapter';
import {
  createAuthoringForm, getAuthoringForm, createWorkflowReturnContext, completeWorkflowReturnContext,
  getWorkflowVersionCards, saveWorkflowVersionCards, ApiRequestError,
  type AuthoringFormDraft, type WorkflowReturnContext, type WorkflowAuthoringFormInput,
} from '@/lib/api';
const form: WorkflowAuthoringFormInput = {
  mode:'workflow',name:'原稿',purpose:'  原文\r\n',input:'',checks:'',steps:'',output:'',basis:'',notes:'',assets:[],basis_file_ids:[],
  cards:{schema_version:'workflow_cards/v1',form_revision:0,start_fields:[],output_fields:[],steps:[{
    step_id:'a',description:'新能力',skill_ref:null,handling:null,items_source:null,inputs:{},handoff_text:'原文',handoff:[],collect_sources:[],
  }]},
};
const context: WorkflowReturnContext = {context_id:'ctx',request_id:'req',step_id:'a',source_revision:0,step_hash:'h',child_form_draft_id:'child',state:'pending'};
const parent: AuthoringFormDraft = {form_draft_id:'parent',schema_version:'authoring_form_v1',revision:0,state:'editing',created_at:'now',updated_at:'now',form,
  workflow_return_contexts:{ctx:context}};
const dom = new JSDOM('<!doctype html><body><p role="status"></p>');
const status = dom.window.document.querySelector('[role=status]')!;

test('server draft restores pending across browsers and completion pins exact version', () => {
  const clone = structuredClone(parent);
  const pending = restoreWorkflowReturn(clone,'ctx');
  assert.equal(pending.state,'pending');
  status.textContent = pending.state;
  assert.equal(status.textContent,'pending');
  clone.revision = 1;
  clone.workflow_return_contexts!.ctx = {...context,state:'completed',skill_id:'child-skill',version_id:'old-exact'};
  if (clone.form.mode === 'workflow') clone.form.cards.steps[0].skill_ref={skill_id:'child-skill',skill_version_id:'old-exact'};
  const completed = restoreWorkflowReturn(clone,'ctx');
  assert.equal(completed.state,'completed');
  if (completed.state === 'completed') assert.equal(completed.pin.skill_version_id,'old-exact');
  assert.equal(parent.form.purpose,'  原文\r\n');
});
test('cancel deleted card and mismatched later pin cannot fabricate completion', () => {
  const cancelled = structuredClone(parent);cancelled.workflow_return_contexts!.ctx.state='cancelled';
  assert.equal(restoreWorkflowReturn(cancelled,'ctx').state,'cancelled');
  const deleted = structuredClone(parent);if(deleted.form.mode==='workflow')deleted.form.cards.steps=[];
  assert.equal(restoreWorkflowReturn(deleted,'ctx').state,'unavailable');
  const changed = structuredClone(parent);changed.workflow_return_contexts!.ctx={...context,state:'completed',skill_id:'s',version_id:'v'};
  assert.equal(restoreWorkflowReturn(changed,'ctx').state,'unavailable');
});
test('late callbacks and other forms preserve newer editor state', () => {
  const newer = {...parent, revision:4};
  assert.equal(acceptWorkflowReturnResponse(newer,{...parent,revision:1}),newer);
  assert.equal(acceptWorkflowReturnResponse(parent,{...parent,form_draft_id:'other',revision:100}),parent);
  const returned = {...parent,revision:1};
  assert.equal(acceptWorkflowReturnResponse(parent,returned),returned);
});
test('API uses shared forms revision host context and both canvas/card hashes', async () => {
  const previous=globalThis.fetch;const calls:Array<{url:string;init:RequestInit}>=[];
  globalThis.fetch=async(url,init={})=>{calls.push({url:String(url),init});return new Response(JSON.stringify({success:true,data:parent}),{status:200});};
  try {
    await createAuthoringForm({create_request_id:'r',form});await getAuthoringForm('a/b');
    await createWorkflowReturnContext('a/b',{expected_revision:2,request_id:'r',step_id:'a'});
    await completeWorkflowReturnContext('a/b','c/d',{expected_revision:3,action:'complete',version_id:'exact-old'});
    await getWorkflowVersionCards('s/x','v/y');
    await saveWorkflowVersionCards('s/x','v/y',{expected_draft_etag_hash:'etag',expected_cards_hash:'cards-hash',cards:form.cards});
    assert.ok(calls[0].url.endsWith('/forms'));
    assert.equal(calls[1].init.cache,'no-store');
    assert.ok(calls[2].url.endsWith('/forms/a%2Fb/workflow-return-context'));
    assert.ok(calls[3].url.endsWith('/workflow-return-context/c%2Fd/complete'));
    assert.equal(JSON.parse(String(calls[3].init.body)).version_id,'exact-old');
    assert.equal(calls[4].init.cache,'no-store');
    assert.ok(calls[5].url.endsWith('/skills/s%2Fx/versions/v%2Fy/cards'));
    assert.deepEqual(JSON.parse(String(calls[5].init.body)),{expected_draft_etag_hash:'etag',expected_cards_hash:'cards-hash',cards:form.cards});
    globalThis.fetch=async()=>new Response(JSON.stringify({detail:'form_revision_conflict'}),{status:409});
    await assert.rejects(completeWorkflowReturnContext('p','c',{expected_revision:0,action:'complete',version_id:'v'}),
      e=>e instanceof ApiRequestError&&e.status===409);
    assert.equal(parent.revision,0);
  } finally {globalThis.fetch=previous;}
});

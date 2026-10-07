import assert from 'node:assert/strict';
import React from 'react';
import { JSDOM } from 'jsdom';
const dom = new JSDOM('<!doctype html><html><body></body></html>', { url: 'http://localhost/' });
for (const [key, value] of Object.entries({ window: dom.window, document: dom.window.document, navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement, Node: dom.window.Node, MutationObserver: dom.window.MutationObserver })) Object.defineProperty(globalThis, key, { value, configurable: true });
Object.assign(globalThis, { React, IS_REACT_ACT_ENVIRONMENT: true });
const calls: any[] = []; let rejected = false;
const api = require.resolve('@/lib/api');
require.cache[api] = { id: api, filename: api, loaded: true, exports: {
  submitGeneralAuthoringCandidate: async (id: string, payload: any) => {
    calls.push({ id, payload }); if (rejected) throw new Error('revision_conflict');
    return { ...session, revision: session.revision + 1, current: payload.candidate };
  },
} } as never;
const { render, fireEvent, waitFor, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
const { EvidenceRequirementsEditor } = require('./EvidenceRequirementsEditor');
const session: any = { session_id: 'draft-session', revision: 4, object_type: 'skill', current: {
  display_name: '检查助手', skill_spec: { runtime_mode: 'default', prompt_template: '用户原要求',
    input_schema: { fields: [{ key: 'input', label: '输入', type: 'text' }] }, evidence_requirements: [] },
} };
void (async () => {
  const changes: any[] = []; const dirty: boolean[] = [];
  const view = render(<EvidenceRequirementsEditor session={session} onSessionChange={(s: any) => changes.push(s)} onDirtyChange={(d: boolean) => dirty.push(d)} />);
  fireEvent.click(view.getByRole('button', { name: '添加检查项' }));
  assert.equal((view.getByRole('button', { name: '保存依据要求' }) as HTMLButtonElement).disabled, true);
  assert.equal((view.getByLabelText('依据要求 1') as HTMLSelectElement).value, 'record');
  fireEvent.change(view.getByLabelText('检查项 1'), { target: { value: '剂量' } });
  fireEvent.change(view.getByLabelText('依据要求 1'), { target: { value: 'source_text' } });
  assert.equal(dirty.at(-1), true);
  fireEvent.click(view.getByRole('button', { name: '保存依据要求' }));
  await waitFor(() => assert.equal(changes.length, 1));
  assert.equal(calls[0].payload.expected_revision, 4);
  assert.deepEqual(calls[0].payload.candidate.skill_spec.evidence_requirements, [{ item: '剂量', require: 'source_text' }]);
  assert.equal(calls[0].payload.candidate.skill_spec.prompt_template, '用户原要求');
  assert.equal(dirty.at(-1), false);
  view.rerender(<EvidenceRequirementsEditor session={changes[0]} onSessionChange={(s: any) => changes.push(s)} onDirtyChange={(d: boolean) => dirty.push(d)} />);
  assert.equal((view.getByLabelText('依据要求 1') as HTMLSelectElement).value, 'source_text');
  rejected = true;
  fireEvent.change(view.getByLabelText('依据要求 1'), { target: { value: 'record' } });
  fireEvent.click(view.getByRole('button', { name: '保存依据要求' }));
  await waitFor(() => assert.ok(view.getByRole('alert')));
  assert.equal(changes.length, 1); assert.equal(dirty.at(-1), true, 'failed CAS keeps Apply blocked');
  cleanup(); rejected = false;
  const workflowSession = { ...session, object_type: 'workflow', current: { workflow_spec: { format: 'general_workflow_v2', workflow_definition: { nodes: [] } } } };
  const workflow = render(<EvidenceRequirementsEditor session={workflowSession} onSessionChange={(s: any) => changes.push(s)} onDirtyChange={() => undefined} />);
  fireEvent.click(workflow.getByRole('button', { name: '添加检查项' }));
  fireEvent.change(workflow.getByLabelText('检查项 1'), { target: { value: '内容' } });
  fireEvent.click(workflow.getByRole('button', { name: '保存依据要求' }));
  await waitFor(() => assert.equal(changes.length, 2));
  assert.deepEqual(calls.at(-1).payload.candidate.workflow_spec.evidence_requirements, [{ item: '内容', require: 'record' }]);
  assert.deepEqual(calls.at(-1).payload.candidate.workflow_spec.workflow_definition, { nodes: [] });
  cleanup(); console.log('Evidence requirements DOM: default, save, CAS, preservation and dirty gate passed');
})().catch(e => { console.error(e); process.exitCode = 1; });

import assert from 'node:assert/strict';
import { test } from 'node:test';
import { launchPreparedSkillRun, type PreparedLaunch } from './skill-run-launch';
const origin = { session_id: 'chat', client_request_id: '11111111-1111-4111-8111-111111111111', user_text: '' };
const fixtures: PreparedLaunch[] = [
  { kind: 'general', payload: { skill_id: 'child', skill_version_id: 'pin', input_files: ['a', 'b'], general_input: { record: { encounter_id: 'e', version_id: 'fixed' }, a: 'a', b: ['b'] }, runtime_options: { safe_mode: false, options: {} } } },
  { kind: 'record_batch', payload: { skill_id: 'child', skill_version_id: 'pin', encounters: [{ encounter_id: 'a', version_id: 'a1' }, { encounter_id: 'b', version_id: 'b1' }], focus: '范围', general_input: {} } },
  { kind: 'table', requestedSkill: { skill_id: 'original-child', skill_version_id: 'original-pin' }, payload: { skill_id: 'wrapper', skill_version_id: 'wrapper-pin', file_id: 'a', mapping: {} as never, material_hash: 'hash' } },
];
for (const launch of fixtures) test(`${launch.kind}: formal page and chat share identical business payload; chat_origin is the only addition`, async () => {
  const requests: { url: string; body: unknown }[] = [];
  const original = globalThis.fetch;
  globalThis.fetch = async (url, options) => { requests.push({ url: String(url), body: JSON.parse(String(options?.body)) }); return Response.json({ success: true, data: { run_id: 'same-run' } }); };
  try {
    await launchPreparedSkillRun(launch);
    await launchPreparedSkillRun(launch, origin);
    assert.equal(requests[0].url, requests[1].url);
    assert.deepEqual(requests[0].body, launch.payload);
    assert.deepEqual(requests[1].body, { ...launch.payload, chat_origin: { ...origin, ...(launch.requestedSkill ? { requested_skill_id: 'original-child', requested_version_id: 'original-pin' } : {}) } });
    const expected = launch.kind === 'general' ? '/skill-runs' : launch.kind === 'table' ? '/skill-runs/table-review/start' : '/skill-runs/batch-check';
    assert.ok(requests[1].url.endsWith(expected));
  } finally { globalThis.fetch = original; }
});

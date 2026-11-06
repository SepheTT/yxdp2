import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { mock } from './entry-audit-test-support';
import type { PreparedLaunch } from '@/components/skill-run/skill-run-launch';
const api = require('@/lib/api');
let creates = 0, posts = 0, fail = true, prepares = 0, entered: string[] = [], accepted: unknown[] = [];
mock('@/lib/api', { ...api, createChatSession: async () => { creates++; return { session_id: 'NEW-CHAT' }; } });
mock('@/components/skill-run/skill-run-launch', { launchPreparedSkillRun: async (launch: unknown, origin: unknown) => {
  posts++; accepted.push({ launch, origin }); if (fail) throw Error('响应丢失'); return { run_id: 'same-run' };
} });
const { render, screen, fireEvent, waitFor, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
const { useChatSkillLaunch } = require('./useChatSkillLaunch') as typeof import('./useChatSkillLaunch');
const pending = require('./skill-launch-pending') as typeof import('./skill-launch-pending');
const launch: PreparedLaunch = { kind: 'general', payload: { skill_id: 'skill', skill_version_id: 'fixed', general_input: { record: { encounter_id: 'e', version_id: 'old' } } } };
function Harness() {
  const state = useChatSkillLaunch('user', 'new', id => { entered.push(id); });
  return <><button disabled={state.busy} onClick={() => void state.submit(async () => { prepares++; return launch; }, '', { title: '病历技能' }).catch(() => {})}>发起</button><span>{state.error}</span></>;
}
afterEach(() => { cleanup(); sessionStorage.clear(); creates = posts = prepares = 0; fail = true; accepted = []; entered = []; });
test('new skill launch creates one chat; a lost response retries the exact request after reload without Pi first-turn', async () => {
  render(<Harness />); fireEvent.click(screen.getByText('发起'));
  await waitFor(() => assert.ok(screen.getByText('响应丢失')));
  const key = pending.skillLaunchPendingKey('user', 'new');
  const stored = pending.readPendingSkillLaunch(sessionStorage, key)!;
  assert.equal(stored.origin.user_text, ''); assert.equal(stored.origin.session_id, 'NEW-CHAT');
  assert.equal(sessionStorage.getItem('chat:first-turn:NEW-CHAT'), null);
  cleanup(); fail = false; render(<Harness />);
  await new Promise(resolve => setTimeout(resolve, 10));
  assert.equal(posts, 1, 'mount/refresh never launches');
  fireEvent.click(screen.getByText('发起'));
  await waitFor(() => assert.deepEqual(entered, ['NEW-CHAT']));
  assert.equal(creates, 1); assert.equal(prepares, 1); assert.equal(posts, 2);
  assert.deepEqual(accepted[0], accepted[1]);
  assert.equal(pending.readPendingSkillLaunch(sessionStorage, key), null);
});
test('blocked browser storage prevents POST and preserves the created chat and original payload in memory', async () => {
  const original = window.Storage.prototype.setItem;
  window.Storage.prototype.setItem = () => { throw Error('存储不可用'); };
  try {
    render(<Harness />); fireEvent.click(screen.getByText('发起'));
    await waitFor(() => assert.ok(screen.getByText('存储不可用')));
    assert.equal(posts, 0); assert.equal(creates, 1);
    window.Storage.prototype.setItem = original; fail = false;
    fireEvent.click(screen.getByText('发起'));
    await waitFor(() => assert.deepEqual(entered, ['NEW-CHAT']));
    assert.equal(creates, 1); assert.equal(prepares, 1);
  } finally { window.Storage.prototype.setItem = original; }
});

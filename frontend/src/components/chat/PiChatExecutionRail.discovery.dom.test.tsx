import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import './entry-audit-test-support';
import { parsePiChatActivity } from '@/lib/pi-chat-activity';
import { PiChatExecutionRail } from './PiChatExecutionRail';
const { render, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
afterEach(cleanup);

test('empty keyword retry remains visible and neutral beside a successful second search', () => {
  const snapshot = {
    contract_version: 'pi_chat_activity/v1', snapshot_seq: 4, revision: 'a'.repeat(64), run_status: 'success',
    actions: [
      { action_id: 'first', kind: 'skill_call', title: '查找可用能力', status: 'no_match', summary: '未找到匹配技能，换个关键词继续查找' },
      { action_id: 'second', kind: 'skill_call', title: '查找可用能力', status: 'success' },
    ], summary: { tool_calls: 2, adopted_documents: 0, verification: 'passed' },
  };
  const activity = parsePiChatActivity(snapshot);
  assert.ok(activity);
  assert.equal(parsePiChatActivity({ ...snapshot, run_status: 'no_match' }), null);
  const view = render(<PiChatExecutionRail activity={activity} onSelectRef={() => {}} />);
  const rows = view.getAllByTestId('pi-activity-action');
  assert.equal(rows[0].getAttribute('data-step-status'), 'no_match');
  assert.match(rows[0].textContent || '', /未匹配.*未找到匹配技能/);
  assert.doesNotMatch(rows[0].textContent || '', /未完成/);
  assert.equal(rows[0].querySelector('.text-danger-fg'), null);
  assert.equal(rows[1].getAttribute('data-step-status'), 'success');
});

test('an actual discovery failure keeps its failure icon and label', () => {
  const activity = parsePiChatActivity({
    contract_version: 'pi_chat_activity/v1', snapshot_seq: 4, revision: 'a'.repeat(64), run_status: 'failed',
    actions: [{ action_id: 'failed', kind: 'skill_call', title: '查找可用能力', status: 'failed' }],
    summary: { tool_calls: 1, adopted_documents: 0, verification: 'failed' },
  });
  assert.ok(activity);
  const view = render(<PiChatExecutionRail activity={activity} onSelectRef={() => {}} />);
  const row = view.getByTestId('pi-activity-action');
  assert.match(row.textContent || '', /未完成/);
  assert.ok(row.querySelector('.text-danger-fg'));
});

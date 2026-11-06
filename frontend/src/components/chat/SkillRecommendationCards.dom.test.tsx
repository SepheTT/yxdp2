import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import './entry-audit-test-support';
import type { AgentActivitySelectionCandidate } from './agentActivity';
const { render, fireEvent, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
const { SkillRecommendationCards } = require('./SkillRecommendationCards') as typeof import('./SkillRecommendationCards');
const candidate: AgentActivitySelectionCandidate = {
  skillId: 's', skillVersionId: 'v', name: '合成技能', action: 'inline', executionRoute: 'child_run',
  launchSummary: '选择后准备材料', validatedTarget: { kind: 'current_task' },
  materialRequirements: { description: '公开用途', category: 'data_analysis', chat_prepare_supported: true,
    fields: [{ label: '参考文件', type: 'list<file>', required: true, multiple: true }],
    file_constraints: { accepts_file_types: ['pdf'], max_files_per_run: 3, max_file_size_mb: 10 } },
};
afterEach(cleanup);
test('no candidates renders no recommendation surface', () => {
  const view = render(<SkillRecommendationCards selection={{ reason: 'confirmation_required', candidates: [], seq: 1 }} chatStatus="ready" submitting={false} />);
  assert.equal(view.container.textContent, '');
});
test('shared card displays public materials and passes the precise candidate only on click', () => {
  const selected: AgentActivitySelectionCandidate[] = [];
  const view = render(<SkillRecommendationCards selection={{ reason: 'confirmation_required', candidates: [candidate], moreAvailable: true, seq: 1 }}
    chatStatus="ready" submitting={false} onSelectCapability={value => selected.push(value)} />);
  assert.match(view.container.textContent || '', /公开用途/);
  assert.match(view.container.textContent || '', /参考文件（文件，可多份，必填）/);
  assert.match(view.container.textContent || '', /pdf；最多 3 个；每个不超过 10 MB/);
  assert.match(view.container.textContent || '', /更多技能可在菜单选择/);
  assert.doesNotMatch(view.container.textContent || '', /回复编号/);
  assert.equal(selected.length, 0);
  fireEvent.click(view.getByRole('button', { name: '用这个：合成技能' }));
  assert.deepEqual(selected, [candidate]);
});
test('dedicated skills offer only the run page and honor the same busy guard', () => {
  const dedicated = { ...candidate, action: 'dedicated' as const, materialRequirements: { ...candidate.materialRequirements!, chat_prepare_supported: false } };
  for (const submitting of [false, true]) {
    const view = render(<SkillRecommendationCards selection={{ reason: 'confirmation_required', candidates: [dedicated], seq: 1 }}
      chatStatus="ready" submitting={submitting} onSelectCapability={() => {}} />);
    assert.equal(view.queryByRole('button', { name: /用这个：/ }), null);
    assert.equal((view.getByRole('button', { name: '打开运行页：合成技能' }) as HTMLButtonElement).disabled, submitting);
    cleanup();
  }
});

test('prepare and legacy material recommendations have no native-processing action', () => {
  for (const withRequirements of [false, true]) {
    const view = render(<SkillRecommendationCards selection={{ reason: 'confirmation_required', prepareMode: true,
      candidates: [{ ...candidate, materialRequirements: withRequirements ? candidate.materialRequirements : undefined }], seq: 1 }}
      chatStatus="ready" submitting={false} onSelectCapability={() => {}} onDeclineCapability={() => assert.fail('must not dispatch')} />);
    assert.equal(view.queryByRole('button', { name: '都不用，直接处理' }), null);
    assert.ok(view.getByText('也可从“技能”菜单选择其他技能。'));
    cleanup();
  }
});

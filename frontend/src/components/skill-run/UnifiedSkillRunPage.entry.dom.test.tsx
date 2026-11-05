import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { mock } from '../chat/entry-audit-test-support';
import type { SkillRunConfigV2 } from '@/lib/api';

Object.defineProperty(globalThis, 'self', { value: window, configurable: true });
let config: SkillRunConfigV2;
const api = require('@/lib/api');
mock('@/lib/api', { ...api, getSkillRunConfigV2: async () => config, getSkillRunsMaintenanceStatus: async () => null });
mock('@/components/layout/header', { Header: () => <header /> });
mock('@/components/skill-run/CaseSkillRunPage', { CaseSkillRunPage: () => <div data-testid="dedicated-run-page" /> });
const { render, screen, waitFor, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
const { UnifiedSkillRunPage } = require('./UnifiedSkillRunPage') as typeof import('./UnifiedSkillRunPage');
afterEach(cleanup);

function publishedConfig(overrides: Partial<SkillRunConfigV2> = {}): SkillRunConfigV2 {
  return {
    skill_id: 'published', skill_name: '已发布技能', skill_code: 'published', skill_category: 'general',
    skill_scope: 'general', runtime_adapter: 'deep_agent', selected_version_id: 'v1',
    selected_version_published: true, can_run: true, skill_config_json: {}, output_schema_json: {},
    preferred_entry_shell: null,
    launch_contract: { mode: 'chat', result_surface: 'chat_session', entry_label: '开始运行',
      supports_inline_edit: false, export_formats: [], history_mode: 'session' },
    input_schema: { fields: [{ key: 'encounter', label: '病历', type: 'encounter', required: true },
      { key: 'focus_scope', label: '关注范围', type: 'text' }] },
    ...overrides,
  };
}
for (const shell of [null, 'chat', 'case_workspace'] as const) {
  test(`mode=chat 的运行页按 host shell=${shell} 选择实际入口`, async () => {
    config = publishedConfig({ preferred_entry_shell: shell });
    render(<UnifiedSkillRunPage skillId={config.skill_id} />);
    if (shell === 'case_workspace') {
      await waitFor(() => assert.ok(screen.getByTestId('dedicated-run-page')));
      assert.equal(screen.queryByTestId('skill-run-material-form'), null);
    } else {
      await waitFor(() => assert.ok(screen.getByTestId('skill-run-material-form')));
      assert.ok(screen.getByLabelText('关注范围'));
      assert.equal(screen.queryByTestId('dedicated-run-page'), null);
    }
  });
}

test('运行页保留 case scope 的专用入口分支', async () => {
  config = publishedConfig({ skill_scope: 'case' });
  render(<UnifiedSkillRunPage skillId={config.skill_id} />);
  await waitFor(() => assert.ok(screen.getByTestId('dedicated-run-page')));
  assert.equal(screen.queryByTestId('skill-run-material-form'), null);
});

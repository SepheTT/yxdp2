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
const { render, screen, waitFor, cleanup, fireEvent } = require('@testing-library/react') as typeof import('@testing-library/react');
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

const { runAgainHref, prepareRunAgain, runAgainValues } = require('./runResultActions') as typeof import('./runResultActions');
const longList = Array.from({ length: 60 }, (_, i) => `合成品种${i}(10ml:1g/某厂)`).join('\n');
function askingConfig(overrides: Partial<SkillRunConfigV2> = {}): SkillRunConfigV2 {
  return publishedConfig({ input_schema: { fields: [
    { key: 'encounter', label: '病历', type: 'encounter', required: true },
    { key: 'ask_list', label: '本月重点药品名单', type: 'textarea', name_list: true, asked_at_run: true, required: true },
    { key: 'ask_period', label: '监护时段', type: 'text', asked_at_run: true, required: true, defaultValue: '' },
    { key: 'ask_preset', label: '科室', type: 'text', asked_at_run: true, required: false, defaultValue: '肾内科' },
    { key: 'ask_anticoag', label: '是否抗凝', type: 'select', asked_at_run: true, required: false,
      options: [{ value: '是', label: '是' }, { value: '否', label: '否' }] },
  ] }, ...overrides });
}
function save(runId: string, value: unknown) {
  sessionStorage.setItem(`run-again-values:${runId}`, typeof value === 'string' ? value : JSON.stringify(value));
}
const answers = { ask_list: longList, ask_period: '2026-08-01至2026-08-05', ask_preset: '心内科', ask_anticoag: '可能', ask_gone: '旧问题' };
afterEach(() => sessionStorage.clear());

test('再跑一次：同一版本带回上次填写，长名单完整，覆盖默认值，下拉只收选项内的值', async () => {
  config = askingConfig();
  save('r1', { skill_id: 'published', version_id: 'v1', values: answers });
  render(<UnifiedSkillRunPage skillId="published" versionId="v1" valuesFromRunId="r1" />);
  await waitFor(() => assert.ok(screen.getByText('已带入上次填写的内容，可修改。')));
  assert.equal((screen.getByLabelText(/本月重点药品名单/) as HTMLTextAreaElement).value, longList);
  assert.ok(longList.length > 1000);
  assert.equal((screen.getByLabelText(/监护时段/) as HTMLInputElement).value, '2026-08-01至2026-08-05');
  assert.equal((screen.getByLabelText(/科室/) as HTMLInputElement).value, '心内科');
  assert.equal((screen.getByLabelText(/是否抗凝/) as HTMLSelectElement).value, '');
  assert.equal(sessionStorage.getItem('run-again-values:r1'), null);
  cleanup();
  // Opening the same link again finds nothing to carry and shows an empty form.
  render(<UnifiedSkillRunPage skillId="published" versionId="v1" valuesFromRunId="r1" />);
  await waitFor(() => assert.ok(screen.getByLabelText(/监护时段/)));
  assert.equal((screen.getByLabelText(/监护时段/) as HTMLInputElement).value, '');
  assert.equal(screen.queryByText('已带入上次填写的内容，可修改。'), null);
});

for (const [name, saved] of [
  ['版本不同', { skill_id: 'published', version_id: 'v0', values: answers }],
  ['技能不同', { skill_id: 'other', version_id: 'v1', values: answers }],
  ['缓存损坏', '{"skill_id":'],
  ['缺少版本', { skill_id: 'published', values: answers }],
] as const) {
  test(`再跑一次：${name}时不带回，正常打开空白运行页`, async () => {
    config = askingConfig();
    save('r2', saved);
    render(<UnifiedSkillRunPage skillId="published" versionId="v1" valuesFromRunId="r2" />);
    await waitFor(() => assert.ok(screen.getByLabelText(/监护时段/)));
    assert.equal((screen.getByLabelText(/监护时段/) as HTMLInputElement).value, '');
    assert.equal((screen.getByLabelText(/本月重点药品名单/) as HTMLTextAreaElement).value, '');
    assert.equal(screen.queryByText('已带入上次填写的内容，可修改。'), null);
  });
}

test('再跑一次链接只在答案带编号时带上填写；旧详情缺编号或存储失败不挡再跑', () => {
  const detail: any = { run_id: 'r3', skill_id: 'published', capability_version_id: 'v1',
    material_encounter_id: 'e1', material_record_version_id: 'rv1',
    run_answers: [{ key: 'ask_list', label: '名单', value: longList }, { key: 'ask_period', label: '时段', value: null }] };
  assert.deepEqual(runAgainValues(detail), { ask_list: longList });
  assert.equal(new URL(runAgainHref(detail)!, 'http://x').searchParams.get('values_from'), 'r3');
  prepareRunAgain(detail);
  assert.deepEqual(JSON.parse(sessionStorage.getItem('run-again-values:r3')!),
    { skill_id: 'published', version_id: 'v1', values: { ask_list: longList } });
  const legacy = { ...detail, run_id: 'r4', run_answers: [{ label: '名单', value: longList }] };
  assert.equal(new URL(runAgainHref(legacy)!, 'http://x').searchParams.get('values_from'), null);
  prepareRunAgain(legacy);
  assert.equal(sessionStorage.getItem('run-again-values:r4'), null);
  const setItem = Storage.prototype.setItem;
  Storage.prototype.setItem = () => { throw new Error('QuotaExceededError'); };
  try { assert.doesNotThrow(() => prepareRunAgain({ ...detail, run_id: 'r5' })); }
  finally { Storage.prototype.setItem = setItem; }
});

test('再跑一次：页面上已经填的内容不被上次填写覆盖', async () => {
  config = askingConfig();
  const view = render(<UnifiedSkillRunPage skillId="published" versionId="v1" />);
  await waitFor(() => assert.ok(screen.getByLabelText(/监护时段/)));
  fireEvent.change(screen.getByLabelText(/监护时段/), { target: { value: '本页手填' } });
  save('r6', { skill_id: 'published', version_id: 'v1', values: answers });
  view.rerender(<UnifiedSkillRunPage skillId="published" versionId="v1" valuesFromRunId="r6" />);
  await waitFor(() => assert.ok(screen.getByText('已带入上次填写的内容，可修改。')));
  assert.equal((screen.getByLabelText(/监护时段/) as HTMLInputElement).value, '本页手填');
  assert.equal((screen.getByLabelText(/本月重点药品名单/) as HTMLTextAreaElement).value, longList);
});

test('再跑一次：页面上的填写项都已改过时不带入，也不显示已带入', async () => {
  config = askingConfig({ input_schema: { fields: [
    { key: 'encounter', label: '病历', type: 'encounter', required: true },
    { key: 'ask_period', label: '监护时段', type: 'text', asked_at_run: true, required: true, defaultValue: '' },
  ] } });
  const view = render(<UnifiedSkillRunPage skillId="published" versionId="v1" />);
  await waitFor(() => assert.ok(screen.getByLabelText(/监护时段/)));
  fireEvent.change(screen.getByLabelText(/监护时段/), { target: { value: '本页手填' } });
  save('r7', { skill_id: 'published', version_id: 'v1', values: answers });
  view.rerender(<UnifiedSkillRunPage skillId="published" versionId="v1" valuesFromRunId="r7" />);
  await waitFor(() => assert.equal(sessionStorage.getItem('run-again-values:r7'), null));
  assert.equal((screen.getByLabelText(/监护时段/) as HTMLInputElement).value, '本页手填');
  assert.equal(screen.queryByText('已带入上次填写的内容，可修改。'), null);
});

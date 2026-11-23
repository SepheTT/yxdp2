import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { mock } from './entry-audit-test-support';
import type { ChatSkillRunCardData, SkillRunCreatePayload } from '@/lib/api';
const api = require('@/lib/api');
let nav: string[] = [], creates = 0, loseResponse = false, failCreation = false, failNavigation = false;
let posts: SkillRunCreatePayload[] = [], ordinary: Record<string, unknown>[] = [], history: unknown[] = [];
const params = new URLSearchParams();
mock('next/navigation', { useRouter: () => ({ push: (href: string) => { if (failNavigation) throw Error('跳转失败'); nav.push(href); }, replace() {}, refresh() {} }),
  usePathname: () => '/chat/existing', useSearchParams: () => params });
mock('next/link', React.forwardRef<HTMLAnchorElement, React.ComponentProps<'a'>>((props, ref) => <a {...props} ref={ref} />));
const skill = { skill_id: 'record-skill', skill_name: '固定病历检查', status: 'published', runnable_version_id: 'pinned-v1', skill_category: 'general', skill_scope: 'general', skill_code: 'record' };
const card: ChatSkillRunCardData = { schema: 'chat_skill_run_card/v1', run_id: 'formal', link_id: 'link', title: '固定病历检查', status: 'success', result_kind: 'check', counts: { issues: 2, manual: 1, unfinished: 0, unit: 'item', coverage_known: false }, issues_preview: [], progress_label: '覆盖未确认', report_href: '/skill-runs/formal', can_cancel: false, can_export: false, can_continue: false };
const record = { encounter_id: 'record', version_id: 'fixed-old', runReady: true, record: { encounter_id: 'record', default_run_ready: true } };
mock('@/components/skill-run/RecordPicker', {
  RecordSelectionSummary: ({ onEdit, disabled, records }: { onEdit: () => void; disabled: boolean; records: unknown[] }) => <button type="button" disabled={disabled} onClick={onEdit}>{records.length ? '修改病历' : '选择病历'}</button>,
  RecordPicker: ({ open, onConfirm, onOpenChange }: { open: boolean; onConfirm: (value: unknown[]) => void; onOpenChange: (v: boolean) => void }) => open ? <button type="button" onClick={() => { onConfirm([record]); onOpenChange(false); }}>确认合成固定病历</button> : null,
});
mock('@/lib/api', { ...api,
  getUserId: () => 'synthetic-user',
  listSkills: async () => [skill],
  listChatModels: async () => ({ models: [], chat_skill_launch_supported: true, source_qa_enabled: true, source_qa_default_enabled: true }),
  getSkillRunConfigV2: async () => ({ ...skill, can_run: true, selected_version_id: 'pinned-v1', selected_version_published: true,
    input_schema: { fields: [{ key: 'record', label: '病历', type: 'encounter', required: true }] } }),
  listRunnableEncounters: async () => ({ items: [record.record], total: 1 }),
  listPatientRecordEncounterVersions: async () => ({ items: [{ version_id: 'fixed-old', status: 'active', processing: { classification: { run_ready: true } } }] }),
  refreshPatientRecordBeforeRun: async () => ({ status: 'not_applicable' }),
  createChatSession: async () => { creates++; if (failCreation) throw Error('数据库连接暂不可用'); return { session_id: 'new-chat' }; },
  createUnifiedSkillRun: async (payload: SkillRunCreatePayload) => {
    posts.push(payload);
    history = [{ id: 'request', role: 'user', content: payload.chat_origin?.user_text || '使用此技能处理所选材料', messageType: 'skill_run_request' },
      { id: 'card', role: 'assistant', content: '技能运行', messageType: 'skill_run_card', skillRunCard: card }];
    if (loseResponse) { loseResponse = false; throw Error('响应丢失'); }
    return { run_id: 'formal' };
  },
  getChatSession: async () => ({ session_id: 'existing', messages: history }),
  getChatSkillRunCard: async () => card,
});
globalThis.fetch = async (_url, options) => {
  if (options?.method === 'POST') ordinary.push(JSON.parse(String(options.body)));
  return new Response('0:"普通回答"\nd:{"finishReason":"stop"}\n', { status: 200, headers: { 'x-vercel-ai-data-stream': 'v1' } });
};
const { render, screen, fireEvent, waitFor, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
const { NewTaskComposer } = require('./NewTaskComposer') as typeof import('./NewTaskComposer');
const { ChatView } = require('./ChatView') as typeof import('./ChatView');
const session = { session_id: 'existing', session_type: 'chat', runtime_kind: 'pi_v1', runtime_lifecycle_state: 'open', chat_skill_launch_supported: true, default_skill_id: 'record-skill', default_skill_name: '固定病历检查', source_qa_enabled: true, source_qa_preferences: { default: 'source-qa/v2' } };
afterEach(() => { cleanup(); sessionStorage.clear(); creates = 0; nav = []; posts = []; ordinary = []; history = []; loseResponse = failCreation = failNavigation = false; });
async function chooseRecord() {
  await waitFor(() => assert.ok(screen.getByRole('button', { name: '选择病历' })));
  fireEvent.click(screen.getByRole('button', { name: '选择病历' }));
  fireEvent.click(screen.getByRole('button', { name: '确认合成固定病历' }));
  await waitFor(() => assert.equal((screen.getByRole('button', { name: '发送消息' }) as HTMLButtonElement).disabled, false));
}
test('new task sends a material-only fixed record into a formal run, with no Pi first-turn', async () => {
  render(<NewTaskComposer />);
  await waitFor(() => assert.equal(screen.getByRole('button', { name: '查资料回答' }).getAttribute('aria-pressed'), 'true'));
  await waitFor(() => assert.equal((screen.getByRole('button', { name: '技能' }) as HTMLButtonElement).disabled, false));
  fireEvent.click(screen.getByRole('button', { name: '技能' }));
  fireEvent.click(await screen.findByText('固定病历检查'));
  await chooseRecord();
  assert.equal(screen.queryByRole('button', { name: '查资料回答' }), null);
  fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
  await waitFor(() => assert.deepEqual(nav, ['/chat/new-chat']));
  assert.equal(creates, 1); assert.equal(posts.length, 1); assert.equal(ordinary.length, 0);
  assert.equal(posts[0].skill_version_id, 'pinned-v1');
  assert.equal('source_qa_mode' in posts[0], false);
  assert.deepEqual(posts[0].general_input, { record: { encounter_id: 'record', version_id: 'fixed-old' } });
  assert.equal(posts[0].chat_origin?.user_text, '');
  assert.equal(posts[0].chat_origin?.session_id, 'new-chat');
  assert.equal(sessionStorage.getItem('chat:first-turn:new-chat'), null);
});
test('existing default expands materials, retries an uncertain launch with the same ID and restores one durable card', async () => {
  render(<ChatView sessionId="existing" session={session as never} initialMessages={[]} initialRunProgressByToolCall={{}} models={[]} skills={[skill] as never} onSessionUpdate={() => {}} />);
  await chooseRecord();
  loseResponse = true;
  fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
  await waitFor(() => assert.ok(screen.getByText('响应丢失')));
  fireEvent.click(screen.getByRole('button', { name: '重试原任务' }));
  await waitFor(() => assert.equal(screen.getAllByRole('region', { name: '技能运行结果' }).length, 1));
  assert.equal(creates, 0); assert.equal(posts.length, 2); assert.deepEqual(posts[0], posts[1]); assert.equal(ordinary.length, 0);
  assert.equal(posts[0].chat_origin?.session_id, 'existing');
  assert.equal('source_qa_mode' in posts[0], false);
});
test('dismissing this draft default allows an ordinary prepare-mode question without changing session preference', async () => {
  render(<ChatView sessionId="existing" session={session as never} initialMessages={[]} initialRunProgressByToolCall={{}} models={[]} skills={[skill] as never} onSessionUpdate={() => {}} />);
  await waitFor(() => assert.ok(screen.getByRole('button', { name: '取消技能 固定病历检查' })));
  fireEvent.click(screen.getByRole('button', { name: '取消技能 固定病历检查' }));
  fireEvent.change(screen.getByRole('textbox', { name: '消息' }), { target: { value: '新的普通问题' } });
  fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
  await waitFor(() => assert.equal(ordinary.length, 1));
  assert.equal(ordinary[0].composer_skill_mode, 'prepare');
  assert.equal(ordinary[0].requested_skill_id, undefined);
  assert.equal('source_qa_mode' in ordinary[0], false);
  assert.equal(posts.length, 0);
});

function assertRecoveryBelowComposer() {
  const composer = screen.getByTestId('chat-composer');
  const recovery = screen.getByTestId('new-task-recovery');
  assert.equal(composer.nextElementSibling, recovery, 'recovery belongs directly below the input form in its width container');
  assert.equal(recovery.closest('form'), null);
  return recovery;
}
test('ordinary task creation failure keeps an editable draft and retries below the composer', async () => {
  failCreation = true;
  render(<NewTaskComposer />);
  const input = screen.getByRole('textbox', { name: '消息' }) as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: '原始草稿' } });
  await waitFor(() => assert.equal((screen.getByRole('button', { name: '发送消息' }) as HTMLButtonElement).disabled, false));
  fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
  await waitFor(() => assert.ok(screen.getByText(/创建对话失败：数据库连接暂不可用/)));
  assertRecoveryBelowComposer();
  assert.equal(input.disabled, false); assert.equal(input.value, '原始草稿');
  fireEvent.change(input, { target: { value: '修改后的草稿' } });
  failCreation = false;
  fireEvent.click(screen.getByRole('button', { name: '重试新对话' }));
  await waitFor(() => assert.deepEqual(nav, ['/chat/new-chat']));
  assert.equal(creates, 2);
  assert.equal(JSON.parse(sessionStorage.getItem('chat:first-turn:new-chat')!).content, '修改后的草稿');
  assert.equal(posts.length + ordinary.length, 0);
});
for (const failure of ['storage', 'navigation'] as const) test(`${failure} handoff failure unlocks input and re-enters the one created task`, async () => {
  const original = window.Storage.prototype.setItem;
  if (failure === 'storage') window.Storage.prototype.setItem = function (key, value) {
    if (key.startsWith('chat:first-turn:')) throw Error('存储不可用');
    original.call(this, key, value);
  };
  else failNavigation = true;
  try {
    render(<NewTaskComposer />);
    const input = screen.getByRole('textbox', { name: '消息' }) as HTMLTextAreaElement;
    fireEvent.change(input, { target: { value: '保留交接草稿' } });
    await waitFor(() => assert.equal((screen.getByRole('button', { name: '发送消息' }) as HTMLButtonElement).disabled, false));
    fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
    await waitFor(() => assert.ok(screen.getByText(/对话已创建，但进入失败/)));
    assertRecoveryBelowComposer();
    assert.equal(input.disabled, false); assert.equal(input.value, '保留交接草稿');
    fireEvent.change(input, { target: { value: '保留交接后的编辑' } });
    window.Storage.prototype.setItem = original; failNavigation = false;
    fireEvent.click(screen.getByRole('button', { name: '进入已创建对话' }));
    await waitFor(() => assert.deepEqual(nav, ['/chat/new-chat']));
    assert.equal(creates, 1);
    assert.equal(input.value, '保留交接后的编辑');
    assert.equal(JSON.parse(sessionStorage.getItem('chat:first-turn:new-chat')!).content, '保留交接草稿');
  } finally { window.Storage.prototype.setItem = original; }
});
test('an uncertain new skill launch unlocks its draft and keeps the original request for explicit retry', async () => {
  render(<NewTaskComposer />);
  await waitFor(() => assert.equal((screen.getByRole('button', { name: '技能' }) as HTMLButtonElement).disabled, false));
  fireEvent.click(screen.getByRole('button', { name: '技能' }));
  fireEvent.click(await screen.findByText('固定病历检查'));
  await chooseRecord();
  const input = screen.getByRole('textbox', { name: '消息' }) as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: '检查这份病历' } });
  loseResponse = true;
  fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
  await waitFor(() => assert.ok(screen.getByText(/任务启动或进入未完成：响应丢失/)));
  assertRecoveryBelowComposer();
  assert.equal(input.disabled, false); assert.equal(input.value, '检查这份病历');
  fireEvent.change(input, { target: { value: '继续保留新编辑' } });
  fireEvent.click(screen.getByRole('button', { name: '重试原任务' }));
  await waitFor(() => assert.deepEqual(nav, ['/chat/new-chat']));
  assert.equal(creates, 1); assert.equal(posts.length, 2);
  assert.deepEqual(posts[0], posts[1]); assert.equal(input.value, '继续保留新编辑');
});

import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { mock } from './entry-audit-test-support';
import type { RunProgressState } from '@/lib/run-progress';
const api = require('@/lib/api');
const posts: Record<string, unknown>[] = [], reads: string[][] = [];
let configStatus = 'valid';
const skill = { skill_id: 'material', skill_name: '材料整理', skill_category: 'data_analysis', skill_scope: 'general', status: 'published' };
const config = { ...skill, selected_version_id: 'fixed-v1', selected_version_published: true, can_run: true,
  input_schema: { fields: [{ key: 'requirement', label: '处理要求', type: 'text', required: true }] } };
const candidate = { skill_id: 'material', skill_version_id: 'fixed-v1', skill_name: '材料整理',
  action: 'inline', validated_target: { kind: 'current_task', transport: 'messages' },
  execution_route: 'child_run', launch_summary: '选择后准备材料', selection_source_turn_id: 'origin', content_source: { kind: 'request' },
  material_requirements: { description: '整理所选材料', category: 'data_analysis', chat_prepare_supported: true,
    fields: [{ label: '处理要求', type: 'text', required: true, multiple: false }], file_constraints: {} } };
const progress: RunProgressState = { runId: 'parent', status: 'success', events: [{ seq: 1, event_type: 'capability_selection_required',
  status: 'done', label: '请选择能力', created_at: '2026-11-06T00:00:00Z', payload: { selection: { reason: 'confirmation_required', candidates: [candidate] } } }] };
const messages = [{ id: 'a', role: 'assistant', content: '', parts: [{ type: 'tool-invocation', toolInvocation: {
  toolCallId: 'tool', toolName: 'default_agent', state: 'result', args: {}, result: { ok: true, run_id: 'parent' } } }] }];
mock('next/link', React.forwardRef<HTMLAnchorElement, React.ComponentProps<'a'>>((props, ref) => <a {...props} ref={ref} />));
mock('@/lib/auth-context', { useAuth: () => ({ user: { user_id: 'synthetic-user', role: 'member', access_profile: 'standard' } }) });
mock('./PatientRecordPicker', {
  PatientRecordPicker: ({ open, onSelect, onClose }: { open: boolean; onSelect: (r: unknown) => void; onClose: () => void }) => open ? <button type="button" onClick={() => { onSelect({ encounterId: 'LOCAL_ONLY_RECORD', versionId: 'LOCAL_ONLY_VERSION', label: '合成病历草稿' }); onClose(); }}>确认材料病历</button> : null,
  PatientRecordDraftTag: () => <span>合成病历草稿</span>,
});
mock('@/lib/api', { ...api,
  getUserId: () => 'synthetic-user',
  listSkills: async () => [skill],
  listChatModels: async () => ({ models: [], chat_skill_launch_supported: true }),
  createChatSession: async () => ({ session_id: 'new-material-chat' }),
  getSkillRunConfigV2: async (id: string, version: string) => { reads.push([id, version]);
    if (configStatus === 'denied') throw Error('所选技能已无运行权限');
    return { ...config, selected_version_id: configStatus === 'stale' ? 'new-v2' : 'fixed-v1' }; },
  getChatSession: async () => ({ messages: [], run_progress_by_tool_call: { tool: progress } }),
  createUnifiedSkillRun: async (body: Record<string, unknown>) => { posts.push(body); return { run_id: 'formal' }; },
});
globalThis.fetch = async (_url, options) => {
  if (options?.method === 'POST') posts.push(JSON.parse(String(options.body)));
  return new Response('0:"普通回答"\nd:{"finishReason":"stop"}\n', { status: 200, headers: { 'x-vercel-ai-data-stream': 'v1' } });
};
const { render, screen, fireEvent, waitFor, cleanup } = require('@testing-library/react') as typeof import('@testing-library/react');
const { ChatView } = require('./ChatView') as typeof import('./ChatView');
function show() { return render(<ChatView sessionId="existing" session={{ session_id: 'existing', session_type: 'chat', runtime_kind: 'pi_v1',
  runtime_lifecycle_state: 'open', chat_skill_launch_supported: true } as never} initialMessages={messages as never}
  initialRunProgressByToolCall={{ tool: progress }} models={[]} skills={[skill] as never} onSessionUpdate={() => {}} />); }
afterEach(() => { cleanup(); posts.length = reads.length = 0; configStatus = 'valid'; sessionStorage.clear(); });

test('restored recommendation preserves text and exact version; sending uses C formal launch', async () => {
  show();
  assert.equal(screen.getAllByTestId('skill-recommendation-cards').length, 1);
  assert.ok(screen.getByText('整理所选材料'));
  assert.ok(screen.getByText(/材料要求：/));
  const input = screen.getByRole('textbox', { name: '消息' }) as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: '  原有补充要求  ' } });
  fireEvent.click(screen.getByRole('button', { name: '用这个：材料整理' }));
  await waitFor(() => assert.ok(screen.getByTestId('skill-run-material-form')));
  assert.equal(input.value, '  原有补充要求  '); assert.equal(posts.length, 0);
  assert.ok(reads.every(([id, version]) => id === 'material' && version === 'fixed-v1'));
  assert.equal((screen.getByRole('button', { name: '发送消息' }) as HTMLButtonElement).disabled, true);
  fireEvent.click(screen.getByRole('button', { name: '将输入文字用于此项' }));
  fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
  await waitFor(() => assert.equal(posts.length, 1));
  assert.equal(posts[0].skill_version_id, 'fixed-v1');
  assert.deepEqual(posts[0].general_input, { requirement: '原有补充要求' });
  assert.equal((posts[0].chat_origin as Record<string, unknown>).selection_source_turn_id, 'origin');
  assert.equal((posts[0].chat_origin as Record<string, unknown>).user_text, '  原有补充要求  ');
  assert.equal(posts[0].requested_skill_id, undefined);
});

test('ordinal only prepares; cancel starts nothing and preserves the entered number', async () => {
  show();
  const input = screen.getByRole('textbox', { name: '消息' }) as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: '1' } }); fireEvent.submit(input.closest('form')!);
  await waitFor(() => assert.ok(screen.getByTestId('skill-material-checklist')));
  assert.equal(input.value, '1'); assert.equal(posts.length, 0);
  fireEvent.click(screen.getByRole('button', { name: '取消技能 材料整理' }));
  await waitFor(() => assert.equal(screen.queryByTestId('skill-material-checklist'), null));
  assert.equal(input.value, '1'); assert.equal(posts.length, 0);
});

for (const state of ['stale', 'denied']) test(`${state} recommendation refuses execution and latest-version fallback`, async () => {
  configStatus = state; show();
  const input = screen.getByRole('textbox', { name: '消息' }) as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: '保留草稿' } });
  fireEvent.click(screen.getByRole('button', { name: '用这个：材料整理' }));
  await waitFor(() => assert.ok(screen.getByText(state === 'stale' ? '所选技能版本已失效或无运行权限，请从技能菜单重新选择' : '所选技能已无运行权限')));
  assert.equal(screen.queryByTestId('skill-material-checklist'), null);
  assert.equal(input.value, '保留草稿'); assert.equal(posts.length, 0);
  assert.deepEqual(reads, [['material', 'fixed-v1']]);
});

async function chooseMaterialRecord() {
  fireEvent.click(screen.getByRole('button', { name: '添加内容' }));
  fireEvent.click(screen.getByRole('button', { name: /选病历/ }));
  fireEvent.click(screen.getByRole('button', { name: '确认材料病历' }));
}
test('record shortcut sends only material intent and keeps its fixed identity in the draft', async () => {
  show(); await chooseMaterialRecord();
  const input = screen.getByRole('textbox', { name: '消息' }) as HTMLTextAreaElement;
  assert.equal(input.value, '请推荐能处理所选病历的技能');
  fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
  await waitFor(() => assert.equal(posts.length, 1));
  assert.equal(posts[0].composer_intent, 'material_task');
  assert.equal(posts[0].composer_skill_mode, 'prepare');
  assert.equal(JSON.stringify(posts[0]).includes('LOCAL_ONLY'), false);
  assert.ok(screen.getByText('合成病历草稿'));
  assert.equal(input.value, '请推荐能处理所选病历的技能');
});
test('new-task record shortcut transfers local draft while the first request contains no record ID', async () => {
  const { NewTaskComposer } = require('./NewTaskComposer') as typeof import('./NewTaskComposer');
  const { parsePendingFirstTurn, pendingFirstTurnRequestBody } = require('./first-turn') as typeof import('./first-turn');
  render(<NewTaskComposer />); await chooseMaterialRecord();
  await waitFor(() => assert.equal((screen.getByRole('button', { name: '发送消息' }) as HTMLButtonElement).disabled, false));
  fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
  await waitFor(() => assert.ok(sessionStorage.getItem('chat:first-turn:new-material-chat')));
  const pending = parsePendingFirstTurn(sessionStorage.getItem('chat:first-turn:new-material-chat')!)!;
  assert.equal(pending.materialRecord?.versionId, 'LOCAL_ONLY_VERSION');
  assert.equal(pending.composerIntent, 'material_task');
  assert.equal(JSON.stringify(pendingFirstTurnRequestBody(pending)).includes('LOCAL_ONLY'), false);
  assert.equal(posts.length, 0);
});

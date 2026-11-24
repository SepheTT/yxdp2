import assert from 'node:assert/strict';
import { afterEach, test } from 'node:test';
import React from 'react';
import { mock } from './entry-audit-test-support';
import type { RunProgressState } from '@/lib/run-progress';
const api = require('@/lib/api');
const posts: Record<string, unknown>[] = [], reads: string[][] = [];
let configStatus = 'valid';
let recordRequired = false, recordDenied = false;
let fixedVersionMissing = false;
let restoredHistory: unknown[] = [];
let streamResponse: Response | undefined;
const recordChecks: string[] = [];
const persistedRecord = { encounter_id: 'SENT_RECORD', version_id: 'SENT_FIXED_VERSION', label: '发送时的病历', source_turn_id: 'origin' };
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
mock('@/lib/auth-context', { useAuth: () => ({ user: { user_id: 'synthetic-user', role: 'member', access_profile: 'standard' } }) , useOptionalAuth: () => ({ user: { user_id: 'synthetic-user', role: 'member', access_profile: 'standard' } }) });
mock('./PatientRecordPicker', {
  PatientRecordPicker: ({ open, onSelect, onClose }: { open: boolean; onSelect: (r: unknown) => void; onClose: () => void }) => open ? <button type="button" onClick={() => { onSelect({ encounterId: 'LOCAL_ONLY_RECORD', versionId: 'LOCAL_ONLY_VERSION', label: '合成病历草稿' }); onClose(); }}>确认材料病历</button> : null,
  PatientRecordDraftTag: () => <span>合成病历草稿</span>,
});
mock('@/lib/api', { ...api,
  getUserId: () => 'synthetic-user',
  listSkills: async () => [skill],
  listChatModels: async () => ({ models: [], chat_skill_launch_supported: true, source_qa_enabled: true, source_qa_default_enabled: true }),
  createChatSession: async () => ({ session_id: 'new-material-chat' }),
  listRunnableEncounters: async () => ({ items: recordDenied ? [] : ['LOCAL_ONLY_RECORD', 'SENT_RECORD'].map(id => ({ encounter_id: id,
    display_summary: id === 'SENT_RECORD' ? '发送时的病历' : '当前明确选择的病历',
    identifier_summary: [{ identifier_type: 'medical_record_no', raw_value: id === 'SENT_RECORD' ? 'SENT-001' : 'LOCAL-002' }], default_readable_version_id: 'NEWER_VERSION', default_run_ready: true })), total: recordDenied ? 0 : 2 }),
  getPatientRecordEncounter: async () => { throw Error('无权访问所选病历'); },
  listPatientRecordEncounterVersions: async (id: string) => { recordChecks.push(id); if (recordDenied) throw Error('无权访问所选病历');
    return { items: (fixedVersionMissing ? ['NEWER_VERSION'] : ['LOCAL_ONLY_VERSION', 'SENT_FIXED_VERSION', 'NEWER_VERSION']).map(version_id => ({ version_id, status: 'active', processing: { classification: { run_ready: true } } })) }; },
  getSkillRunConfigV2: async (id: string, version: string) => { reads.push([id, version]);
    if (configStatus === 'denied') throw Error('所选能力已无运行权限');
    return { ...config, ...(recordRequired ? { input_schema: { fields: [{ key: 'record', label: '一次就诊', type: 'encounter', required: true }] } } : {}), selected_version_id: configStatus === 'stale' ? 'new-v2' : 'fixed-v1' }; },
  getChatSession: async () => ({ messages: restoredHistory, run_progress_by_tool_call: { tool: progress } }),
  createUnifiedSkillRun: async (body: Record<string, unknown>) => { posts.push(body); return { run_id: 'formal' }; },
});
globalThis.fetch = async (_url, options) => {
  if (options?.method === 'POST') posts.push(JSON.parse(String(options.body)));
  if (streamResponse) return streamResponse;
  return new Response('0:"普通回答"\nd:{"finishReason":"stop"}\n', { status: 200, headers: { 'x-vercel-ai-data-stream': 'v1' } });
};
const { render, screen, fireEvent, waitFor, cleanup, act } = require('@testing-library/react') as typeof import('@testing-library/react');
const { ChatView } = require('./ChatView') as typeof import('./ChatView');
function show(history: unknown[] = messages) { restoredHistory = history; return render(<ChatView sessionId="existing" session={{ session_id: 'existing', session_type: 'chat', runtime_kind: 'pi_v1',
  runtime_lifecycle_state: 'open', chat_skill_launch_supported: true, source_qa_enabled: true, source_qa_preferences: { default: 'source-qa/v2' } } as never} initialMessages={history as never}
  initialRunProgressByToolCall={{ tool: progress }} models={[]} skills={[skill] as never} onSessionUpdate={() => {}} />); }
afterEach(() => { cleanup(); posts.length = reads.length = recordChecks.length = 0; configStatus = 'valid'; recordRequired = recordDenied = fixedVersionMissing = false; restoredHistory = []; streamResponse = undefined; sessionStorage.clear(); });

for (const earlyCompletedEvent of [false, true]) test(`recommendation delivery stays in progress after early ${earlyCompletedEvent ? 'completed event' : 'qualified activity'} until the cards arrive and the stream finishes`, async (t) => {
  let controller!: ReadableStreamDefaultController<Uint8Array>;
  streamResponse = new Response(new ReadableStream<Uint8Array>({ start(c) { controller = c; } }), {
    headers: { 'content-type': 'text/plain', 'x-vercel-ai-data-stream': 'v1' },
  });
  t.after(() => { try { controller.close(); } catch { /* Already finished. */ } });
  const view = show([]);
  await chooseMaterialRecord();
  const input = screen.getByRole('textbox', { name: '消息' });
  fireEvent.change(input, { target: { value: '请推荐能处理所选病历的技能' } });
  fireEvent.submit(input.closest('form')!);
  await waitFor(() => assert.equal(posts.length, 1));
  assert.equal(posts[0].composer_intent, 'material_task');
  assert.equal(posts[0].composer_skill_mode, 'prepare');
  const toolCallId = 'default-agent:delayed-recommendation';
  const activity = {
    contract_version: 'pi_chat_activity/v1', snapshot_seq: 8, revision: 'a'.repeat(64), run_status: 'success',
    actions: [
      { action_id: 'find', kind: 'skill_call', title: '查找可用能力', status: 'success' },
      { action_id: 'select', kind: 'skill_call', title: '等待选择能力', status: 'success' },
      { action_id: 'finalization', kind: 'finalization', title: '整理依据并生成答案', summary: '等待选择能力', status: 'success' },
    ],
    summary: { tool_calls: 2, adopted_documents: 0, verification: 'passed' },
  };
  const send = async (lines: string[]) => act(async () => {
    controller.enqueue(new TextEncoder().encode(lines.join('\n') + '\n'));
  });
  await send([
    '9:' + JSON.stringify({ toolCallId, toolName: 'default_agent', args: {} }),
    '2:' + JSON.stringify([{ type: 'run_progress', toolCallId, runId: 'delayed-run', activity,
      events: earlyCompletedEvent ? [{ seq: 8, event_type: 'completed', status: 'done', label: '执行完成' }] : [] }]),
  ]);
  await waitFor(() => assert.ok(screen.getByText('整理依据并生成答案')));
  // Hold the stream open at the original gap: completion is known but its
  // public selection has not arrived. No clock or real service is involved.
  assert.equal(screen.queryByTestId('skill-recommendation-cards'), null);
  assert.ok(screen.getByRole('button', { name: '停止生成' }));
  assert.equal(screen.queryByText('已生成结果') === null, true, 'no empty completed-result title while delivery is pending');
  assert.match(screen.getByTestId('pi-execution-rail').textContent || '', /进行中/);
  assert.equal(view.container.querySelector('[data-assistant-turn-status]')?.getAttribute('data-assistant-turn-status'), 'running');

  await send(['2:' + JSON.stringify([{ type: 'run_progress', toolCallId, runId: 'delayed-run', events: [
    { ...progress.events[0], seq: 9 },
  ] }])]);
  await waitFor(() => assert.ok(screen.getByTestId('skill-recommendation-cards')));
  assert.ok(screen.getByText('请选择一个能力继续'));
  assert.match(screen.getByTestId('pi-execution-rail').textContent || '', /进行中/);
  assert.ok(screen.getByRole('button', { name: '停止生成' }));

  await send([
    'a:' + JSON.stringify({ toolCallId, result: JSON.stringify({ contract_version: 'pi_default_agent_terminal/v1', run_id: 'delayed-run', status: 'success' }) }),
    'd:' + JSON.stringify({ finishReason: 'stop' }),
  ]);
  await act(async () => { controller.close(); });
  await waitFor(() => assert.ok(screen.getByRole('button', { name: '发送消息' })));
  assert.equal(screen.queryByRole('button', { name: '停止生成' }), null);
  assert.match(screen.getByTestId('pi-execution-rail').textContent || '', /已完成/);
  assert.equal(screen.getAllByTestId('skill-recommendation-cards').length, 1);
  assert.equal(screen.queryByText('已生成结果'), null);
  assert.equal(view.container.querySelector('[data-assistant-turn-status]')?.getAttribute('data-assistant-turn-status'), 'success');
});

const recordHistory = () => [{ id: 'original-user', role: 'user', content: '请推荐能处理所选病历的技能', parts: [], composerRecord: persistedRecord }, ...messages,
  { id: 'other-user', role: 'user', content: '另一个任务', parts: [], composerRecord: { ...persistedRecord, encounter_id: 'OTHER_RECORD', source_turn_id: 'other-turn' } }];

test('refresh restores only the recommendation turn record; use-this revalidates and never POSTs', async () => {
  recordRequired = true;
  const view = show(recordHistory());
  view.unmount(); sessionStorage.clear(); // No browser draft survives the refresh.
  show(recordHistory());
  assert.equal(recordChecks.length, 0); assert.equal(posts.length, 0);
  fireEvent.click(screen.getByRole('button', { name: '用这个：材料整理' }));
  await waitFor(() => assert.ok(screen.getByText('病案号 SENT-001 · 固定版本 · 可处理')));
  assert.deepEqual(recordChecks, ['SENT_RECORD']);
  assert.equal(screen.queryByText(/还缺：一次就诊/), null);
  assert.equal(posts.length, 0);
});

test('restored record without current access stays missing and never POSTs', async () => {
  recordRequired = recordDenied = true; show(recordHistory());
  fireEvent.click(screen.getByRole('button', { name: '用这个：材料整理' }));
  await waitFor(() => assert.ok(screen.getByText(/还缺：一次就诊.*无权访问所选病历/)));
  assert.equal(screen.queryByText(/固定版本 · 可处理/), null);
  assert.equal((screen.getByRole('button', { name: '发送消息' }) as HTMLButtonElement).disabled, true);
  assert.equal(posts.length, 0);
});

test('the current explicitly chosen record wins over the recommendation snapshot', async () => {
  recordRequired = true; show(recordHistory()); await chooseMaterialRecord();
  fireEvent.click(screen.getByRole('button', { name: '用这个：材料整理' }));
  await waitFor(() => assert.ok(screen.getByText('病案号 LOCAL-002 · 固定版本 · 可处理')));
  assert.deepEqual(recordChecks, ['LOCAL_ONLY_RECORD']);
  assert.equal(screen.queryByText('病案号 SENT-001 · 固定版本 · 可处理'), null);
  assert.equal(posts.length, 0);
});

test('a missing fixed version stays missing even when a newer runnable version exists', async () => {
  recordRequired = fixedVersionMissing = true; show(recordHistory());
  fireEvent.click(screen.getByRole('button', { name: '用这个：材料整理' }));
  await waitFor(() => assert.ok(screen.getByText(/还缺：一次就诊.*预选病历暂不可运行/)));
  assert.equal(screen.queryByText(/固定版本 · 可处理/), null);
  assert.equal(posts.length, 0);
});

test('a newly chosen record replaces the record retained by cancelling the checklist', async () => {
  recordRequired = true; show(recordHistory());
  fireEvent.click(screen.getByRole('button', { name: '用这个：材料整理' }));
  await waitFor(() => assert.ok(screen.getByText('病案号 SENT-001 · 固定版本 · 可处理')));
  fireEvent.click(screen.getByRole('button', { name: '取消选择 材料整理' }));
  await chooseMaterialRecord();
  fireEvent.click(screen.getByRole('button', { name: '用这个：材料整理' }));
  await waitFor(() => assert.ok(screen.getByText('病案号 LOCAL-002 · 固定版本 · 可处理')));
  assert.equal(screen.queryByText('病案号 SENT-001 · 固定版本 · 可处理'), null);
  assert.equal(screen.queryByText(/份病历将逐份检查/), null);
  assert.equal(posts.length, 0);
});

test('old history without a saved record stays missing rather than guessing a record', async () => {
  recordRequired = true; show();
  fireEvent.click(screen.getByRole('button', { name: '用这个：材料整理' }));
  await waitFor(() => assert.ok(screen.getByText('还缺：一次就诊')));
  assert.deepEqual(recordChecks, []); assert.equal(posts.length, 0);
});

test('terminal no-match receipt is promoted to the existing recommendation surface after history restore', () => {
  const events = progress.events;
  progress.events = [{ seq: 1, event_type: 'capability_selection_required', status: 'done', label: '暂无可用能力', created_at: '2026-11-06T00:00:00Z',
    payload: { selection: { reason: 'no_match', candidates: [], composer_skill_mode: 'prepare', composer_intent: 'material_task' } } }];
  try {
    show();
    assert.equal(screen.getAllByTestId('skill-recommendation-cards').length, 1);
    assert.match(screen.getByRole('status').textContent || '', /当前没有能处理这份材料的可用能力/);
    assert.ok(screen.getByText(/联系管理员/));
    assert.equal(screen.queryByRole('button', { name: /用这个：/ }), null);
    assert.equal(posts.length, 0);
    assert.equal(reads.length, 0);
  } finally { progress.events = events; }
});

test('restored recommendation preserves text and exact version; sending uses C formal launch', async () => {
  show();
  assert.equal(screen.getAllByTestId('skill-recommendation-cards').length, 1);
  assert.ok(screen.getByText('整理所选材料'));
  assert.ok(screen.getByText(/要准备什么|无需另备材料|需提供/));
  const input = screen.getByRole('textbox', { name: '消息' }) as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: '  原有补充要求  ' } });
  fireEvent.click(screen.getByRole('button', { name: '用这个：材料整理' }));
  await waitFor(() => assert.ok(screen.getByTestId('skill-run-material-form')));
  assert.ok(screen.getByText('这次按所选能力处理材料'));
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
  assert.equal('source_qa_mode' in posts[0], false);
});

test('ordinal only prepares; cancel starts nothing and preserves the entered number', async () => {
  show();
  const input = screen.getByRole('textbox', { name: '消息' }) as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: '1' } }); fireEvent.submit(input.closest('form')!);
  await waitFor(() => assert.ok(screen.getByTestId('skill-material-checklist')));
  assert.equal(input.value, '1'); assert.equal(posts.length, 0);
  fireEvent.click(screen.getByRole('button', { name: '取消选择 材料整理' }));
  await waitFor(() => assert.equal(screen.queryByTestId('skill-material-checklist'), null));
  assert.equal(input.value, '1'); assert.equal(posts.length, 0);
});

for (const state of ['stale', 'denied']) test(`${state} recommendation refuses execution and latest-version fallback`, async () => {
  configStatus = state; show();
  const input = screen.getByRole('textbox', { name: '消息' }) as HTMLTextAreaElement;
  fireEvent.change(input, { target: { value: '保留草稿' } });
  fireEvent.click(screen.getByRole('button', { name: '用这个：材料整理' }));
  await waitFor(() => assert.ok(screen.getByText(state === 'stale' ? '所选能力版本已失效或无运行权限，请从能力菜单重新选择' : '所选能力已无运行权限')));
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
  show(); assert.ok(screen.getByRole('button', { name: /回答方式.*直接给出处/ }));
  await chooseMaterialRecord();
  assert.equal(screen.queryByRole('button', { name: /^回答方式/ }), null);
  assert.ok(screen.getByText('这次按所选材料处理'));
  const input = screen.getByRole('textbox', { name: '消息' }) as HTMLTextAreaElement;
  assert.equal(input.value, '请推荐能处理所选病历的能力');
  fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
  await waitFor(() => assert.equal(posts.length, 1));
  assert.equal(posts[0].composer_intent, 'material_task');
  assert.equal(posts[0].composer_skill_mode, 'prepare');
  assert.equal('source_qa_mode' in posts[0], false);
  assert.deepEqual(posts[0].composer_record, { encounter_id: 'LOCAL_ONLY_RECORD', version_id: 'LOCAL_ONLY_VERSION', label: '合成病历草稿' });
  assert.ok(screen.getByText('合成病历草稿'));
  assert.equal(input.value, '请推荐能处理所选病历的能力');
});
for (const mode of ['source_qa', 'enhanced'] as const) test(`new-task record shortcut with ${mode} persists the fixed record without Q&A mode`, async () => {
  const { NewTaskComposer } = require('./NewTaskComposer') as typeof import('./NewTaskComposer');
  const { parsePendingFirstTurn, pendingFirstTurnRequestBody } = require('./first-turn') as typeof import('./first-turn');
  render(<NewTaskComposer />);
  fireEvent.click(await screen.findByRole('button', { name: /^回答方式/ }));
  fireEvent.click(screen.getByRole('button', { name: mode === 'source_qa' ? /^直接给出处/ : /^尝试再核对/ }));
  await chooseMaterialRecord();
  fireEvent.change(screen.getByRole('textbox', { name: '消息' }), { target: { value: '帮我检查这份病历围手术期抗菌药物预防用药是否合理' } });
  assert.equal(screen.queryByRole('button', { name: /^回答方式/ }), null);
  await waitFor(() => assert.equal((screen.getByRole('button', { name: '发送消息' }) as HTMLButtonElement).disabled, false));
  fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
  await waitFor(() => assert.ok(sessionStorage.getItem('chat:first-turn:new-material-chat')));
  const pending = parsePendingFirstTurn(sessionStorage.getItem('chat:first-turn:new-material-chat')!)!;
  assert.equal(pending.materialRecord?.versionId, 'LOCAL_ONLY_VERSION');
  assert.equal(pending.composerIntent, 'material_task');
  assert.equal(pending.sourceQaMode, undefined);
  assert.equal('source_qa_mode' in pendingFirstTurnRequestBody(pending), false);
  assert.deepEqual(pendingFirstTurnRequestBody(pending).composer_record, { encounter_id: 'LOCAL_ONLY_RECORD', version_id: 'LOCAL_ONLY_VERSION', label: '合成病历草稿' });
  assert.equal(posts.length, 0);
  cleanup();
  render(<ChatView sessionId="new-material-chat" session={{ session_id: 'new-material-chat', session_type: 'chat', runtime_kind: 'pi_v1', source_qa_enabled: true } as never}
    initialMessages={[]} initialRunProgressByToolCall={{}} models={[]} skills={[skill] as never} onSessionUpdate={() => {}} initialSubmission={pending} />);
  await waitFor(() => assert.equal(posts.length, 1));
  assert.equal(posts[0].composer_intent, 'material_task');
  assert.equal(posts[0].composer_skill_mode, 'prepare');
  assert.equal(posts[0].content, '帮我检查这份病历围手术期抗菌药物预防用药是否合理');
  assert.equal('source_qa_mode' in posts[0], false);
  assert.deepEqual(posts[0].composer_record, { encounter_id: 'LOCAL_ONLY_RECORD', version_id: 'LOCAL_ONLY_VERSION', label: '合成病历草稿' });
});

test('restoring an older frozen material handoff strips its source_qa preference at transport', async () => {
  render(<ChatView sessionId="old-material" session={{ session_id: 'old-material', session_type: 'chat', runtime_kind: 'pi_v1', source_qa_enabled: true } as never}
    initialMessages={[]} initialRunProgressByToolCall={{}} models={[]} skills={[]} onSessionUpdate={() => {}}
    initialSubmission={{ submissionId: 'old-submit', content: '处理病历', files: [], referencedFiles: [], sourceQaMode: 'source_qa', composerSkillMode: 'prepare', composerIntent: 'material_task' }} />);
  await waitFor(() => assert.equal(posts.length, 1));
  assert.equal(posts[0].composer_intent, 'material_task');
  assert.equal('source_qa_mode' in posts[0], false);
});

test('cancelling a skill with unassigned records keeps task verification and recommendation routing', async () => {
  show(); await chooseMaterialRecord();
  fireEvent.click(screen.getByRole('button', { name: '用这个：材料整理' }));
  await waitFor(() => assert.ok(screen.getByText(/1 份病历尚未分配/)));
  fireEvent.click(screen.getByRole('button', { name: '取消选择 材料整理' }));
  await waitFor(() => assert.ok(screen.getByText(/已选 1 份固定版本病历/)));
  assert.equal(screen.queryByRole('button', { name: /^回答方式/ }), null);
  assert.ok(screen.getByText('这次按所选材料处理'));
  fireEvent.click(screen.getByRole('button', { name: '发送消息' }));
  await waitFor(() => assert.equal(posts.length, 1));
  assert.equal(posts[0].composer_intent, 'material_task');
  assert.equal('source_qa_mode' in posts[0], false);
  assert.deepEqual(posts[0].composer_record, { encounter_id: 'LOCAL_ONLY_RECORD', version_id: 'LOCAL_ONLY_VERSION', label: '当前明确选择的病历' });
});

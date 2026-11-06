import { strict as assert } from "node:assert";

import type {
  AgentActivitySelection,
  AgentActivitySelectionCandidate,
} from "./agentActivity";
import {
  capabilitySelectionCandidateForOrdinal,
  capabilitySelectionNeedsMaterials,
  createFreshDedicatedSkillTask,
  currentCapabilitySelection,
  dispatchCapabilitySelection,
  dispatchCapabilityNativeSelection,
  guardCapabilitySelectionSubmit,
  parseCapabilitySelectionOrdinal,
  shouldIgnoreCapabilitySelectionStop,
  terminalRunIdNeedingHydration,
  canApplyTerminalHistoryHydration,
} from "./capabilitySelection";
import {
  KB_FAST_BETA_SCOPE_NOTICE,
  KB_FAST_BETA_SOURCE_ENTRY_LABEL,
  effectiveChatRequestTransport,
  executeChatStop,
  finishChatRequestLifecycle,
  initialKbAnswerMode,
  isOneShotEvidenceRequest,
  isKbFastAnswerEnabled,
  kbFastBetaSourceEntryMode,
  kbAnswerModeUsesDirectEndpoint,
  latestKbAnswerProgress,
  documentAnswerModeForCurrentRequest,
  fastAnswerRecentContext,
  freshKbAnswerProgress,
  requestedSkillIdForCurrentRequest,
  shouldCancelAgentRunForTransport,
} from "./ChatView";
import type { RunProgressState } from "@/lib/run-progress";

const childCandidate: AgentActivitySelectionCandidate = {
  skillId: "skill-child",
  skillVersionId: "version-skill-child",
  name: "能力一",
  description: "生成可下载结果",
  action: "inline",
  validatedTarget: { kind: "current_task", transport: "messages" },
  launchSummary: "在当前任务中使用",
  executionRoute: "child_run",
  selectionSourceTurnId: "chat-turn-child",
};
const secondCandidate: AgentActivitySelectionCandidate = {
  skillId: "skill-second",
  skillVersionId: "version-skill-second",
  name: "能力二",
  action: "inline",
  validatedTarget: { kind: "current_task", transport: "messages" },
  launchSummary: "在当前任务中使用",
  executionRoute: "child_run",
  selectionSourceTurnId: "chat-turn-second",
};
const entryShellCandidate: AgentActivitySelectionCandidate = {
  skillId: "skill-shell",
  skillVersionId: "version-skill-shell",
  name: "正式工作台",
  action: "dedicated",
  validatedTarget: {
    kind: "case_workspace",
    product_entry: "/skills/skill-shell/run?skill_version_id=version-skill-shell",
  },
  launchSummary: "在新的专用任务中继续",
  warning: "将打开新的专用任务。",
  handoffContext: {
    parentRunId: "parent-run",
    parentSessionId: "parent-session",
    originalRequest: "执行请求",
    fileIds: [],
    referencedFileIds: [],
    selectedDocumentIds: [],
    selectedCollectionIds: [],
  },
  executionRoute: "entry_shell",
  preferredEntryShell: "case_workspace",
};
const pinnedCandidate: AgentActivitySelectionCandidate = {
  skillId: "skill-pinned",
  skillVersionId: "version-skill-pinned",
  name: "专用演示任务",
  action: "dedicated",
  validatedTarget: {
    kind: "pinned_skill_chat",
    fresh_task_endpoint: "/api/v1/chat/pinned-sessions/fresh",
    product_entry: "/skills/skill-pinned/chat",
  },
  launchSummary: "在新的专用任务中继续",
  warning: "将创建新的专用任务；已有活动任务会归档并保留历史。",
  handoffContext: {
    parentRunId: "parent-run",
    parentSessionId: "parent-session",
    originalRequest: "帮我完成演示文稿",
    fileIds: ["file-1"],
    referencedFileIds: ["file-2"],
    selectedDocumentIds: ["doc-1"],
    selectedCollectionIds: ["collection-1"],
  },
  executionRoute: "child_run",
  preferredEntryShell: "chat",
};
const selection: AgentActivitySelection = {
  reason: "ambiguous",
  candidates: [childCandidate, secondCandidate],
  seq: 10,
};
const twentyCandidateSelection: AgentActivitySelection = {
  reason: "ambiguous",
  candidates: Array.from({ length: 20 }, (_, index) => ({
    skillId: `skill-${index + 1}`,
    skillVersionId: `version-skill-${index + 1}`,
    name: `能力${index + 1}`,
    action: "inline" as const,
    validatedTarget: { kind: "current_task", transport: "messages" },
    launchSummary: "在当前任务中使用",
    executionRoute: "child_run" as const,
    selectionSourceTurnId: `chat-turn-${index + 1}`,
  })),
  seq: 11,
};

function selectionProgress(
  candidate: AgentActivitySelectionCandidate,
  seq = 1,
): RunProgressState {
  return {
    runId: `run-${candidate.skillId}`,
    status: "success",
    events: [{
      seq,
      event_type: "tool_call_finished",
      status: "done",
      label: "请选择能力",
      payload: {
        tool: "request_skill_selection",
        selection: {
          reason: "confirmation_required",
          candidates: [{
            skill_id: candidate.skillId,
            skill_version_id: candidate.skillVersionId,
            skill_name: candidate.name,
            description: candidate.description,
            action: candidate.action,
            validated_target: candidate.validatedTarget,
            launch_summary: candidate.launchSummary,
            warning: candidate.warning,
            handoff_context: candidate.handoffContext ? {
              parent_run_id: candidate.handoffContext.parentRunId,
              parent_session_id: candidate.handoffContext.parentSessionId,
              original_request: candidate.handoffContext.originalRequest,
              file_ids: candidate.handoffContext.fileIds,
              referenced_file_ids: candidate.handoffContext.referencedFileIds,
              selected_document_ids: candidate.handoffContext.selectedDocumentIds,
              selected_collection_ids: candidate.handoffContext.selectedCollectionIds,
            } : undefined,
            execution_route: candidate.executionRoute,
            preferred_entry_shell: candidate.preferredEntryShell,
            selection_source_turn_id: candidate.selectionSourceTurnId,
            ...(candidate.contentSourceKind ? { content_source: { kind: candidate.contentSourceKind } } : {}),
          }],
        },
      },
    }],
  };
}

function hostPreDispatchProgress(count: number, seq = 1): RunProgressState {
  return {
    runId: "run-host-pre-dispatch",
    status: "success",
    events: [
      {
        seq,
        event_type: "capability_selection_required",
        status: "done",
        label: "请选择能力",
        payload: {
          decision_source: "host_pre_dispatch_multiple_candidates",
          model_action: true,
          selection: {
            reason: "ambiguous",
            candidates: Array.from({ length: count }, (_, index) => ({
              skill_id: `skill-${index + 1}`,
              skill_version_id: `version-skill-${index + 1}`,
              skill_name: `能力${index + 1}`,
              action: "inline",
              validated_target: { kind: "current_task", transport: "messages" },
              launch_summary: "在当前任务中使用",
              execution_route: "child_run",
              selection_source_turn_id: "chat-turn-host",
            })),
          },
        },
      },
      {
        seq: seq + 1,
        event_type: "tool_call_finished",
        status: "done",
        label: "调用子技能",
        payload: { tool: "run_skill", ok: true },
      },
    ],
  };
}

function assistantMessage(...toolCallIds: string[]) {
  return {
    role: "assistant",
    parts: toolCallIds.map((toolCallId) => ({
      type: "tool-invocation",
      toolInvocation: { toolCallId },
    })),
  };
}

async function flushPromises() {
  await new Promise<void>((resolve) => setTimeout(resolve, 0));
}

async function main() {
  const originalFetch = globalThis.fetch;
  const directFreshResponse = {
    session: { session_id: "fresh-session" },
    session_id: "fresh-session",
    replayed: false,
    navigation_href: "/chat/fresh-session",
    warnings: [],
    first_turn: {
      contractVersion: 2,
      submissionId: "capability-action:request",
      content: "执行请求",
      answerMode: "deep_agent",
      selectedDocumentIds: [],
      selectedCollectionIds: [],
      requestedSkillId: "skill-pinned",
      requestedSkillVersionId: "version-skill-pinned",
      files: [],
      referencedFiles: [],
    },
  };
  globalThis.fetch = async () => new Response(JSON.stringify(directFreshResponse), {
    status: 200,
    headers: { "Content-Type": "application/json" },
  });
  assert.equal((await createFreshDedicatedSkillTask({
    skill_id: "skill-pinned",
    skill_version_id: "version-skill-pinned",
    client_request_id: "capability-parent:skill-pinned",
    original_request: "执行请求",
    file_ids: [],
    referenced_file_ids: [],
    selected_document_ids: [],
    selected_collection_ids: [],
    parent_run_id: "parent",
    parent_session_id: "parent-session",
    validated_target: pinnedCandidate.validatedTarget,
    archive_existing_active: true,
  })).session_id, "fresh-session", "the API's direct FastAPI response must be accepted");
  globalThis.fetch = originalFetch;

  assert.equal(
    terminalRunIdNeedingHydration({
      running: { runId: "run-running", status: "running", events: [] },
      terminal: { runId: "run-terminal", status: "success", events: [] },
    }, new Set()),
    "run-terminal",
    "a terminal stream transition must trigger one authoritative tail hydration",
  );
  assert.equal(
    terminalRunIdNeedingHydration({
      running: { runId: "run-running", status: "running", events: [] },
      terminal: { runId: "run-terminal", status: "success", events: [] },
    }, new Set(["run-terminal"])),
    null,
    "a terminal run must not be hydrated repeatedly",
  );
  assert.equal(
    terminalRunIdNeedingHydration({
      terminal: { runId: "run-terminal", status: "success", events: [] },
      running: { runId: "run-running", status: "running", events: [] },
    }, new Set()),
    null,
    "an older terminal run must not trigger polling while the latest run is active",
  );
  assert.equal(canApplyTerminalHistoryHydration("streaming", false), false);
  assert.equal(canApplyTerminalHistoryHydration("submitted", false), false);
  assert.equal(canApplyTerminalHistoryHydration("ready", true), false);
  assert.equal(
    canApplyTerminalHistoryHydration("ready", false),
    true,
    "the persisted terminal snapshot is applied only after streaming finishes",
  );

  assert.equal(
    isKbFastAnswerEnabled(),
    process.env.NEXT_PUBLIC_KB_FAST_ANSWER_ENABLED?.trim().toLowerCase() === "true",
  );
  assert.equal(isKbFastAnswerEnabled("false"), false);
  assert.equal(isKbFastAnswerEnabled("yes"), false);
  assert.equal(isKbFastAnswerEnabled(" TRUE "), true);
  assert.equal(initialKbAnswerMode(false), "deep_agent");
  assert.equal(initialKbAnswerMode(true), "fast_answer");
  assert.equal(
    KB_FAST_BETA_SCOPE_NOTICE,
    "适合正文类知识查询；复杂表格、完整目录、孤立脚注和多阶段研究可能只能提供部分结果。",
  );
  assert.equal(KB_FAST_BETA_SOURCE_ENTRY_LABEL, "查看相关原文");
  assert.equal(kbFastBetaSourceEntryMode(), "evidence_first");
  assert.equal(kbAnswerModeUsesDirectEndpoint(kbFastBetaSourceEntryMode(), true), true);
  assert.equal(kbAnswerModeUsesDirectEndpoint("fast_answer", false), false);
  assert.equal(kbAnswerModeUsesDirectEndpoint("fast_answer", true), true);
  assert.equal(kbAnswerModeUsesDirectEndpoint("evidence_first", false), true);
  assert.equal(kbAnswerModeUsesDirectEndpoint("deep_agent", true), false);
  assert.equal(effectiveChatRequestTransport("messages", "fast_answer"), "messages");
  assert.equal(effectiveChatRequestTransport("fast_answer", "messages"), "fast_answer");
  assert.equal(effectiveChatRequestTransport(null, "fast_answer"), "fast_answer");
  assert.equal(shouldCancelAgentRunForTransport("messages"), true);
  assert.equal(shouldCancelAgentRunForTransport("fast_answer"), false);
  assert.equal(isOneShotEvidenceRequest("fast_answer", "evidence_first"), true);
  assert.equal(isOneShotEvidenceRequest("fast_answer", "fast_answer"), false);
  assert.equal(isOneShotEvidenceRequest("messages", "evidence_first"), false);

  for (const terminal of ["success", "error", "stop"] as const) {
    const evidenceFirstRef = { current: true };
    const activeTransportRef: { current: "fast_answer" | "messages" | null } = {
      current: "fast_answer",
    };
    let answerMode = "evidence_first";
    let activeTransport: "fast_answer" | "messages" | null = "fast_answer";
    let progress: { stage: string; message: string } | null = {
      stage: "validating",
      message: "正在核验引用和来源",
    };
    finishChatRequestLifecycle({
      terminal,
      evidenceFirstRequestActiveRef: evidenceFirstRef,
      activeRequestTransportRef: activeTransportRef,
      setActiveRequestTransport: (next) => { activeTransport = next; },
      setKbAnswerMode: (next) => { answerMode = next; },
      setKbAnswerProgress: (next) => { progress = next; },
    });
    assert.equal(answerMode, "fast_answer", `${terminal} must consume one-shot evidence mode`);
    assert.equal(evidenceFirstRef.current, false);
    assert.equal(activeTransportRef.current, null);
    assert.equal(activeTransport, null);
    assert.equal(progress, null);
  }

  const directStopEffects: string[] = [];
  await executeChatStop({
    transport: "fast_answer",
    currentRunId: "unrelated-agent-run",
    updatePendingCancel: () => { directStopEffects.push("pending-cancel"); },
    cancelAgentRun: async () => { directStopEffects.push("cancel-agent"); },
    clearPendingCancelIfMatches: () => { directStopEffects.push("clear-pending"); },
    stopLocalStream: () => { directStopEffects.push("stop-stream"); },
    finishRequest: (terminal) => { directStopEffects.push(`finish-${terminal}`); },
    clearAttachments: () => { directStopEffects.push("clear-attachments"); },
  });
  assert.deepEqual(directStopEffects, ["stop-stream", "finish-stop", "clear-attachments"]);

  const frozenMessagesStopEffects: string[] = [];
  await executeChatStop({
    transport: effectiveChatRequestTransport("messages", "fast_answer"),
    currentRunId: "messages-run",
    updatePendingCancel: (intent) => { frozenMessagesStopEffects.push(`pending-${intent.kind}`); },
    cancelAgentRun: async (runId) => { frozenMessagesStopEffects.push(`cancel-${runId}`); },
    clearPendingCancelIfMatches: (runId) => { frozenMessagesStopEffects.push(`clear-${runId}`); },
    stopLocalStream: () => { frozenMessagesStopEffects.push("stop-stream"); },
    finishRequest: (terminal) => { frozenMessagesStopEffects.push(`finish-${terminal}`); },
    clearAttachments: () => { frozenMessagesStopEffects.push("clear-attachments"); },
  });
  assert.deepEqual(frozenMessagesStopEffects, [
    "pending-specific",
    "cancel-messages-run",
    "clear-messages-run",
    "stop-stream",
    "finish-stop",
    "clear-attachments",
  ]);

  const earlyMessagesStopEffects: string[] = [];
  await executeChatStop({
    transport: "messages",
    currentRunId: null,
    updatePendingCancel: (intent) => { earlyMessagesStopEffects.push(`pending-${intent.kind}`); },
    cancelAgentRun: async () => { earlyMessagesStopEffects.push("cancel-agent"); },
    clearPendingCancelIfMatches: () => { earlyMessagesStopEffects.push("clear-pending"); },
    stopLocalStream: () => { earlyMessagesStopEffects.push("stop-stream"); },
    finishRequest: (terminal) => { earlyMessagesStopEffects.push(`finish-${terminal}`); },
    clearAttachments: () => { earlyMessagesStopEffects.push("clear-attachments"); },
  });
  assert.deepEqual(earlyMessagesStopEffects, [
    "pending-any-running",
    "stop-stream",
    "finish-stop",
    "clear-attachments",
  ]);
  assert.deepEqual(latestKbAnswerProgress([
    [{ type: "kb_answer_progress", stage: "retrieving", message: "正在检索并核验资料" }],
    [{ type: "kb_answer_progress", stage: "validating", message: "正在核验引用和来源" }],
  ]), {
    stage: "validating",
    message: "正在核验引用和来源",
  });
  assert.equal(latestKbAnswerProgress([{ type: "kb_answer_progress", stage: "unknown", message: "x" }]), null);
  assert.deepEqual(freshKbAnswerProgress([
    { type: "kb_answer_progress", stage: "retrieving", message: "旧阶段" },
    { type: "kb_answer_progress", stage: "generating", message: "新阶段" },
  ], 1), {
    cursor: 2,
    progress: { stage: "generating", message: "新阶段" },
  });
  assert.deepEqual(freshKbAnswerProgress([
    { type: "kb_answer_progress", stage: "retrieving", message: "新请求阶段" },
  ], 2), {
    cursor: 1,
    progress: { stage: "retrieving", message: "新请求阶段" },
  });

  const recent = fastAnswerRecentContext([
    { id: "u0", role: "user", content: "older" },
    { id: "a0", role: "assistant", content: "older answer", parts: [{ type: "tool-invocation", toolInvocation: { result: "PRIVATE_TOOL_RESULT" } }] },
    { id: "u1", role: "user", content: "question one" },
    { id: "a1", role: "assistant", content: "answer one" },
    { id: "u2", role: "user", content: "question two" },
    { id: "a2", role: "assistant", content: "answer two" },
    { id: "current", role: "user", content: "current full question" },
  ] as any, "current");
  assert.deepEqual(recent, [
    { role: "user", content: "question one" },
    { role: "assistant", content: "answer one" },
    { role: "user", content: "question two" },
    { role: "assistant", content: "answer two" },
  ]);
  assert.equal(JSON.stringify(recent).includes("PRIVATE_TOOL_RESULT"), false);

  assert.equal(
    requestedSkillIdForCurrentRequest({ requested_skill_id: " skill-exact " }),
    "skill-exact",
    "the clicked CTA should bind only its current request",
  );
  assert.equal(
    requestedSkillIdForCurrentRequest(undefined),
    null,
    "a later ordinary submit must not inherit the prior target",
  );
  assert.equal(
    requestedSkillIdForCurrentRequest({ requested_skill_id: 42, unrelated: "value" }),
    null,
    "only a current string target is allowlisted",
  );
  assert.equal(
    documentAnswerModeForCurrentRequest({ document_answer_mode: "model_general" }),
    "model_general",
    "an explicit model-general click should bind only its current request",
  );
  assert.equal(
    documentAnswerModeForCurrentRequest({ document_answer_mode: "document_only" }),
    null,
    "ordinary document turns should keep the default request shape",
  );

  const positiveOrdinals = [
    "2",
    "第2个",
    "第 2 个",
    "选2",
    "选第2个",
    "选择第 2 个",
  ];
  for (const input of positiveOrdinals) {
    assert.equal(parseCapabilitySelectionOrdinal(input), 2, `expected ordinal for ${input}`);
    assert.equal(
      capabilitySelectionCandidateForOrdinal(input, selection)?.skillId,
      "skill-second",
      `expected second candidate for ${input}`,
    );
  }
  for (const ordinal of [1, 6, 10, 20]) {
    assert.equal(parseCapabilitySelectionOrdinal(String(ordinal)), ordinal);
    assert.equal(
      capabilitySelectionCandidateForOrdinal(String(ordinal), twentyCandidateSelection)?.skillId,
      `skill-${ordinal}`,
      `expected candidate ${ordinal}`,
    );
  }

  const negativeOrdinals = [
    "0",
    "21",
    "3",
    "2.5",
    "第二个",
    "最后一个",
    "能力二",
    "第2个做成10页",
    "我觉得第2个可能更好",
    "2个",
  ];
  for (const input of negativeOrdinals) {
    assert.equal(
      capabilitySelectionCandidateForOrdinal(input, selection),
      null,
      `must not infer a candidate for ${input}`,
    );
  }
  assert.equal(
    capabilitySelectionCandidateForOrdinal("3", selection),
    null,
    "ordinals beyond the current visible candidate list must be rejected",
  );
  assert.equal(
    shouldIgnoreCapabilitySelectionStop(2, true),
    true,
    "the residual second click must not turn a selection double-click into cancel",
  );
  assert.equal(
    shouldIgnoreCapabilitySelectionStop(1, true),
    false,
    "a later deliberate stop click must remain available",
  );
  assert.equal(
    shouldIgnoreCapabilitySelectionStop(2, false),
    false,
    "ordinary chat stop behavior must remain unchanged",
  );

  const progressOne = selectionProgress(childCandidate);
  const progressTwo = selectionProgress(secondCandidate, 2);
  const progressMap = {
    "tool-one": progressOne,
    "tool-two": progressTwo,
    "unrelated-old-tool": selectionProgress(entryShellCandidate, 99),
  };

  assert.equal(
    currentCapabilitySelection(
      [assistantMessage("tool-one"), { role: "user", parts: [] }],
      progressMap,
    ),
    null,
    "a trailing user turn must invalidate the previous selection",
  );
  assert.equal(
    currentCapabilitySelection(
      [assistantMessage("tool-one"), { role: "assistant", parts: [] }],
      progressMap,
    ),
    null,
    "a later assistant without selection must invalidate the previous selection",
  );
  assert.equal(
    currentCapabilitySelection(
      [{ role: "assistant", parts: [] }],
      progressMap,
    ),
    null,
    "unrelated progress entries must never be scanned",
  );
  assert.equal(
    currentCapabilitySelection(
      [assistantMessage("tool-one", "tool-two")],
      progressMap,
    )?.candidates[0]?.skillId,
    "skill-second",
    "the last structured selection in the final assistant part order must win",
  );
  assert.equal(
    currentCapabilitySelection(
      [assistantMessage("tool-one")],
      progressMap,
    )?.candidates[0]?.skillId,
    "skill-child",
    "hydrated final assistant messages must recover their exact linked selection",
  );

  const hostSelection = currentCapabilitySelection(
    [assistantMessage("tool-host")],
    { "tool-host": hostPreDispatchProgress(6) },
  );
  assert.equal(
    hostSelection?.candidates.length,
    6,
    "the host pre-dispatch CTA must reach the rendered selection with all candidates",
  );
  assert.equal(
    hostSelection?.candidates[2]?.skillId,
    "skill-3",
    "delivered candidate order must survive the progress projection",
  );
  assert.equal(
    capabilitySelectionCandidateForOrdinal("第 3 个", hostSelection)?.skillId,
    "skill-3",
    "ordinal replies must resolve against the host pre-dispatch CTA",
  );
  assert.equal(
    capabilitySelectionCandidateForOrdinal("20", currentCapabilitySelection(
      [assistantMessage("tool-host-20")],
      { "tool-host-20": hostPreDispatchProgress(20) },
    ))?.skillId,
    "skill-20",
    "the twentieth host candidate must be selectable by ordinal",
  );

  const hostLock = { current: false };
  const hostAppends: Array<{ options: unknown }> = [];
  const hostDispatched = dispatchCapabilitySelection(
    hostSelection!.candidates[2],
    "第 3 个",
    {
      status: "ready",
      lock: hostLock,
      setSubmitting: () => undefined,
      clearInput: () => undefined,
      append: (_message, options) => {
        hostAppends.push({ options });
        return Promise.resolve();
      },
      confirmDedicated: () => true,
      createDedicatedTask: () => Promise.reject(new Error("not used")),
      persistFirstTurn: () => undefined,
      navigate: () => {
        throw new Error("child selection must not navigate");
      },
    },
  );
  assert.equal(hostDispatched, true, "clicking a host CTA candidate should dispatch once");
  await flushPromises();
  assert.equal(hostAppends.length, 1, "the host CTA click must produce exactly one request");
  assert.deepEqual(
    hostAppends[0].options,
    { body: {
      requested_skill_id: "skill-3",
      requested_skill_version_id: "version-skill-3",
      selection_source_turn_id: "chat-turn-host",
    } },
    "only the clicked capability may be bound to the follow-up request",
  );

  let resolveNative!: () => void;
  const nativeRequest = new Promise<void>((resolve) => { resolveNative = resolve; });
  const nativeLock = { current: false };
  const nativeSubmitting: boolean[] = [];
  const nativeAppends: unknown[] = [];
  let nativeClears = 0;
  const nativeOptions = {
    status: "ready",
    lock: nativeLock,
    setSubmitting: (value: boolean) => nativeSubmitting.push(value),
    clearInput: () => { nativeClears += 1; },
    append: (message: unknown, options: unknown) => {
      nativeAppends.push({ message, options });
      return nativeRequest;
    },
  };
  assert.equal(dispatchCapabilityNativeSelection("chat-turn-host", nativeOptions), true);
  assert.equal(dispatchCapabilityNativeSelection("chat-turn-host", nativeOptions), false);
  assert.equal(dispatchCapabilitySelection(childCandidate, "1", {
    ...nativeOptions, confirmDedicated: () => true, createDedicatedTask: () => Promise.reject(new Error("not used")),
    persistFirstTurn: () => undefined, navigate: () => undefined,
  }), false);
  assert.deepEqual(nativeAppends, [{
    message: { role: "user", content: "都不用，直接处理" },
    options: { body: { selection_source_turn_id: "chat-turn-host", capability_selection_decision: "native" } },
  }]);
  assert.equal(nativeClears, 1);
  assert.equal(guardCapabilitySelectionSubmit(nativeLock.current, () => undefined), true);
  resolveNative();
  await nativeRequest;
  await flushPromises();
  assert.equal(nativeLock.current, false);
  assert.deepEqual(nativeSubmitting, [true, false]);
  for (const status of ["submitted", "streaming", "error"]) {
    assert.equal(dispatchCapabilityNativeSelection("chat-turn-host", { ...nativeOptions, status }), false);
  }
  assert.equal(dispatchCapabilityNativeSelection("", nativeOptions), false);
  assert.equal(nativeAppends.length, 1);
  let nativeErrors = 0;
  for (const append of [
    () => Promise.reject(new Error("aborted")),
    () => { throw new Error("sync failure"); },
  ]) {
    dispatchCapabilityNativeSelection("chat-turn-host", { ...nativeOptions, append, onError: () => { nativeErrors += 1; } });
    await flushPromises();
    assert.equal(nativeLock.current, false);
  }
  assert.equal(nativeErrors, 2);

  let resolveChild!: () => void;
  const childRequest = new Promise<void>((resolve) => {
    resolveChild = resolve;
  });
  const childLock = { current: false };
  const childSubmitting: boolean[] = [];
  const childAppends: Array<{ message: unknown; options: unknown }> = [];
  let childInputClears = 0;
  let simulatedInput = "第 1 个";
  const childOptions = {
    status: "ready",
    lock: childLock,
    setSubmitting: (value: boolean) => childSubmitting.push(value),
    clearInput: () => {
      childInputClears += 1;
      simulatedInput = "";
    },
    append: (message: { role: "user"; content: string }, options: { body: { requested_skill_id: string; requested_skill_version_id: string; selection_source_turn_id: string } }) => {
      childAppends.push({ message, options });
      return childRequest;
    },
    confirmDedicated: () => true,
    createDedicatedTask: () => Promise.reject(new Error("not used")),
    persistFirstTurn: () => undefined,
    navigate: (_href: string) => {
      throw new Error("child selection must not navigate");
    },
  };

  assert.equal(
    dispatchCapabilitySelection(childCandidate, "第 1 个", childOptions),
    true,
    "the first child selection should acquire the lock",
  );
  assert.equal(
    dispatchCapabilitySelection(childCandidate, "第 1 个", childOptions),
    false,
    "a synchronous duplicate must be rejected",
  );
  assert.equal(childAppends.length, 1, "a duplicate selection must produce exactly one append");
  assert.deepEqual(childAppends[0], {
    message: { role: "user", content: "第 1 个" },
    options: {
      body: {
        requested_skill_id: "skill-child",
        requested_skill_version_id: "version-skill-child",
        selection_source_turn_id: "chat-turn-child",
      },
    },
  });
  assert.equal(childInputClears, 1, "the ordinal input should be cleared once");
  assert.equal(childLock.current, true, "the lock must stay held while append is pending");

  let repeatedNormalRequests = 0;
  const repeatedShiftEnterContexts = [
    { label: "attached file", hasAttachments: true, hasReferences: false },
    { label: "referenced file", hasAttachments: false, hasReferences: true },
  ];
  for (const context of repeatedShiftEnterContexts) {
    let prevented = 0;
    const blocked = guardCapabilitySelectionSubmit(
      childLock.current,
      () => {
        prevented += 1;
      },
    );
    if (
      !blocked
      && !simulatedInput.trim()
      && (context.hasAttachments || context.hasReferences)
    ) {
      repeatedNormalRequests += 1;
    }
    assert.equal(blocked, true, `${context.label} repeat must be blocked while selection submits`);
    assert.equal(prevented, 1, `${context.label} repeat must prevent the form submit`);
  }
  assert.equal(
    repeatedNormalRequests,
    0,
    "attachment/reference fallback must not create a second empty Chat request",
  );
  assert.equal(
    childAppends.length,
    1,
    "repeated Shift+Enter must leave exactly one selection append/request",
  );

  resolveChild();
  await childRequest;
  await flushPromises();
  assert.equal(childLock.current, false, "the lock must release when append settles");
  assert.deepEqual(childSubmitting, [true, false], "submitting UI must follow the lock lifecycle");

  let unlockedPrevented = 0;
  assert.equal(
    guardCapabilitySelectionSubmit(childLock.current, () => {
      unlockedPrevented += 1;
    }),
    false,
    "ordinary submits must remain available after the selection request settles",
  );
  assert.equal(unlockedPrevented, 0);

  const rejectedLock = { current: false };
  let rejectedErrors = 0;
  assert.equal(
    dispatchCapabilitySelection(childCandidate, "1", {
      ...childOptions,
      lock: rejectedLock,
      setSubmitting: () => undefined,
      clearInput: () => undefined,
      append: () => Promise.reject(Object.assign(new Error("cancelled"), { name: "AbortError" })),
      onError: () => {
        rejectedErrors += 1;
      },
    }),
    true,
  );
  await flushPromises();
  assert.equal(rejectedLock.current, false, "error or abort must release the child lock");
  assert.equal(rejectedErrors, 1, "a rejected append should be surfaced once");

  let blockedAppendCount = 0;
  assert.equal(
    dispatchCapabilitySelection(childCandidate, "1", {
      ...childOptions,
      status: "streaming",
      lock: { current: false },
      append: () => {
        blockedAppendCount += 1;
        return Promise.resolve();
      },
    }),
    false,
    "non-ready chat status must reject selection",
  );
  assert.equal(blockedAppendCount, 0);

  const dedicatedLock = { current: false };
  const dedicatedRequests: unknown[] = [];
  const dedicatedNavigations: string[] = [];
  const persisted: string[] = [];
  let dedicatedErrors = 0;
  const dedicatedOptions = {
    status: "ready",
    lock: dedicatedLock,
    setSubmitting: (_value: boolean) => undefined,
    clearInput: () => undefined,
    append: () => Promise.reject(new Error("dedicated must not append in the parent")),
    confirmDedicated: () => true,
    createDedicatedTask: (request: unknown) => {
      dedicatedRequests.push(request);
      return Promise.resolve({ session_id: "fresh-session", navigation_href: "/chat/fresh-session",
        first_turn: { id: "first" } } as any);
    },
    persistFirstTurn: (sessionId: string) => { persisted.push(sessionId); },
    navigate: (href: string) => dedicatedNavigations.push(href),
    onError: () => { dedicatedErrors += 1; },
  };
  // Cancelling the confirmation creates nothing and releases the selection.
  assert.equal(dispatchCapabilitySelection(pinnedCandidate, "1",
    { ...dedicatedOptions, confirmDedicated: () => false } as any), false);
  assert.equal(dedicatedRequests.length, 0);
  assert.equal(dedicatedLock.current, false);
  // A confirmed skill-chat candidate takes this turn's request and files into a fresh task
  // instead of reopening the capability's previous session.
  assert.equal(dispatchCapabilitySelection(pinnedCandidate, "1", dedicatedOptions as any), true);
  await flushPromises();
  assert.deepEqual(dedicatedRequests, [{
    skill_id: "skill-pinned", skill_version_id: "version-skill-pinned",
    client_request_id: "capability-parent-run:skill-pinned", original_request: "帮我完成演示文稿",
    file_ids: ["file-1"], referenced_file_ids: ["file-2"], selected_document_ids: ["doc-1"],
    selected_collection_ids: ["collection-1"], parent_run_id: "parent-run", parent_session_id: "parent-session",
    validated_target: pinnedCandidate.validatedTarget, archive_existing_active: true,
  }]);
  assert.deepEqual(persisted, ["fresh-session"]);
  assert.deepEqual(dedicatedNavigations, ["/chat/fresh-session"]);
  assert.equal(dedicatedErrors, 0);
  dedicatedLock.current = false;

  const shellLock = { current: false };
  assert.equal(dispatchCapabilitySelection(entryShellCandidate, "1", {
    ...dedicatedOptions,
    lock: shellLock,
  } as any), true);
  assert.equal(shellLock.current, false);
  assert.deepEqual(dedicatedNavigations, ["/chat/fresh-session", "/skills/skill-shell/run?skill_version_id=version-skill-shell"]);

  // Only same-origin host paths are followed; anything else is a visible failure.
  for (const product_entry of [undefined, "https://example.invalid/x", "//example.invalid/x"]) {
    const before = dedicatedNavigations.length;
    const lock = { current: false };
    assert.equal(dispatchCapabilitySelection({ ...entryShellCandidate,
      validatedTarget: { kind: "case_workspace", product_entry } }, "1", { ...dedicatedOptions, lock } as any), false);
    assert.equal(dedicatedNavigations.length, before);
    assert.equal(lock.current, false);
  }
  assert.equal(dedicatedErrors, 3);

  // A run page receives the first file the user attached in Chat; other targets never do.
  const runPageCandidate = { ...entryShellCandidate,
    validatedTarget: { kind: "run_page", product_entry: "/skills/skill-shell/run?skill_version_id=v1" },
    handoffContext: { ...entryShellCandidate.handoffContext!, fileIds: ["file a", "file-b"] } };
  assert.equal(dispatchCapabilitySelection(runPageCandidate, "1", { ...dedicatedOptions, lock: { current: false } } as any), true);
  assert.equal(dedicatedNavigations.at(-1), "/skills/skill-shell/run?skill_version_id=v1&file_id=file%20a");
  // Without a handoff a skill-chat candidate can only open its own entry.
  assert.equal(dispatchCapabilitySelection({ ...pinnedCandidate, handoffContext: undefined },
    "1", { ...dedicatedOptions, lock: { current: false } } as any), true);
  assert.equal(dedicatedNavigations.at(-1), "/skills/skill-pinned/run?skill_version_id=version-skill-pinned");

  // A one-object table skill with a batch entry: an attached file opens the batch entry with that file,
  // and no fresh task is created for a run that would refuse the file.
  const tableSkill = { ...pinnedCandidate, validatedTarget: { ...pinnedCandidate.validatedTarget,
    table_batch_entry: "/skills/batch-1/run?skill_version_id=bv1" } };
  const requestsBefore = dedicatedRequests.length;
  assert.equal(dispatchCapabilitySelection(tableSkill, "1", { ...dedicatedOptions, lock: { current: false } } as any), true);
  assert.equal(dedicatedNavigations.at(-1), "/skills/batch-1/run?skill_version_id=bv1&file_id=file-1");
  assert.equal(dedicatedRequests.length, requestsBefore);
  // Without files the same skill still hands the text request to its own fresh task.
  assert.equal(dispatchCapabilitySelection({ ...tableSkill, handoffContext: { ...tableSkill.handoffContext!, fileIds: [] } },
    "1", { ...dedicatedOptions, lock: { current: false } } as any), true);
  await flushPromises();
  assert.equal(dedicatedRequests.length, requestsBefore + 1);

  assert.equal(capabilitySelectionNeedsMaterials(childCandidate), true);
  for (const contentSourceKind of ['previous_answer', 'artifact'] as const) {
    const sourceCandidate = { ...childCandidate, contentSourceKind };
    assert.equal(capabilitySelectionNeedsMaterials(sourceCandidate), false);
    const selection = currentCapabilitySelection([assistantMessage('source-tool')],
      { 'source-tool': selectionProgress(sourceCandidate) });
    assert.equal(selection?.candidates[0].contentSourceKind, contentSourceKind);
    let body: unknown;
    dispatchCapabilitySelection(sourceCandidate, '处理原回答', { ...childOptions, lock: { current: false },
      append: async (_message, options) => { body = options.body; } });
    await flushPromises();
    assert.equal((body as { composer_skill_mode?: unknown }).composer_skill_mode, null);
  }

  const publicRequirements = { description: '用途', category: 'data_analysis', fields: [{ label: '公开文件', type: 'file', required: true, multiple: false }], file_constraints: {}, chat_prepare_supported: true };
  assert.equal(capabilitySelectionNeedsMaterials({ ...entryShellCandidate, materialRequirements: publicRequirements }), true);
  assert.equal(capabilitySelectionNeedsMaterials({ ...childCandidate, materialRequirements: { ...publicRequirements, chat_prepare_supported: false } }), false);
  const restoredPublic = currentCapabilitySelection([assistantMessage('public-tool')], {
    'public-tool': selectionProgress({ ...childCandidate, materialRequirements: publicRequirements }),
  });
  // The parser only accepts the host wire shape; client camelCase metadata is never trusted as wire metadata.
  assert.equal(restoredPublic?.candidates[0].materialRequirements, undefined);
  console.log("ChatView capability selection request tests passed");
}

void main().catch((error) => {
  console.error(error);
  process.exit(1);
});

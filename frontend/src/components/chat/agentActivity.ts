import type { SkillMaterialRequirements } from "@/lib/api";
import {
  buildProtocolIncidentLedger,
  isRecoveredProtocolMarker,
  isRoundCounterCopy,
  protocolIncidentMarkerFromEvent,
  RUN_PHASE_THINKING_COPY,
  type ProtocolIncidentLedger,
  type RunProgressEvent,
  type RunProgressState,
} from "@/lib/run-progress";

export type AgentActivityStatus = "running" | "success" | "failed" | "cancelled";

export type AgentActivityTask = {
  taskId: string;
  subject: string;
  status: string;
  /** Display projection only; status retains the recorded task fact. */
  displayStatus: string;
  statusLabel: string;
  updatedAt?: string;
  firstSeq: number;
  lastSeq: number;
};

export type AgentActivityDiscovery = {
  state: "running" | "success" | "limited" | "failed";
  title: string;
  summary?: string;
  count?: number;
  seq: number;
};

export type AgentActivitySelectionCandidate = {
  skillId: string;
  skillVersionId: string;
  contentSourceKind?: 'request' | 'previous_answer' | 'artifact';
  name: string;
  description?: string;
  category?: string;
  materialRequirements?: SkillMaterialRequirements;
  action: "inline" | "dedicated";
  validatedTarget: Record<string, unknown>;
  launchSummary: string;
  warning?: string;
  handoffContext?: {
    parentRunId: string;
    parentSessionId: string;
    originalRequest: string;
    fileIds: string[];
    referencedFileIds: string[];
    selectedDocumentIds: string[];
    selectedCollectionIds: string[];
  };
  executionRoute: "child_run" | "entry_shell";
  preferredEntryShell?: "chat" | "case_workspace";
  selectionSourceTurnId?: string;
};

export type AgentActivityDeliveryRecovery = {
  childRunId: string;
  status: "failed" | "recovered";
};

export type AgentActivitySelection = {
  reason: "ambiguous" | "confirmation_required" | "no_match";
  prepareMode?: boolean;
  moreAvailable?: boolean;
  candidates: AgentActivitySelectionCandidate[];
  seq: number;
};

export type AgentActivitySkillCall = {
  key: string;
  name: string;
  status: AgentActivityStatus;
  statusLabel: string;
  detail?: string;
  seq: number;
};

export type AgentActivityNotice = {
  tone: "warning" | "error";
  text: string;
  seq: number;
};

export type AgentActivityStep = {
  seq: number;
  durationMs?: number;
  title: string;
  summary?: string;
  status: string;
};

export type AgentActivityView = {
  status: AgentActivityStatus;
  /** Explicit host control-transfer state; independent of run success. */
  awaitingUserSelection: boolean;
  title: string;
  subtitle: string;
  badgeLabel: string;
  compact: boolean;
  tasks: AgentActivityTask[];
  taskCounts?: Record<string, number>;
  discovery?: AgentActivityDiscovery;
  selection?: AgentActivitySelection;
  deliveryRecovery?: AgentActivityDeliveryRecovery;
  skillCalls: AgentActivitySkillCall[];
  notices: AgentActivityNotice[];
  steps: AgentActivityStep[];
};

const TASK_STATUS_LABELS: Record<string, string> = {
  pending: "待处理",
  in_progress: "进行中",
  completed: "已完成",
  blocked: "需要处理",
  failed: "未完成",
  incomplete: "未完成",
};

const RUN_STATUS_LABELS: Record<AgentActivityStatus, string> = {
  running: "进行中",
  success: "完成",
  failed: "未完成",
  cancelled: "已停止",
};

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

function cleanString(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function cleanStringArray(value: unknown): string[] {
  if (!Array.isArray(value)) return [];
  const result: string[] = [];
  for (const item of value) {
    const clean = cleanString(item);
    if (clean && !result.includes(clean)) result.push(clean);
  }
  return result;
}

function numberValue(value: unknown): number | undefined {
  if (typeof value === "number" && Number.isFinite(value)) return value;
  if (typeof value === "string" && value.trim()) {
    const parsed = Number(value);
    if (Number.isFinite(parsed)) return parsed;
  }
  return undefined;
}

function userCopy(value: unknown): string {
  return cleanString(value)
    .replace(/Default Agent/g, "助手")
    .replace(/tool_runtime_v1/g, "执行过程")
    .replace(/run_id/g, "记录")
    .replace(/child run/gi, "能力调用")
    .replace(/\s*[·-]\s*success\b/gi, " · 已完成")
    .replace(/\s*[·-]\s*failed\b/gi, " · 未完成")
    .replace(/\s*[·-]\s*cancelled\b/gi, " · 已停止")
    .replace(/\s*[·-]\s*running\b/gi, " · 进行中");
}

function payloadOf(event: RunProgressEvent): Record<string, unknown> {
  return asRecord(event.payload);
}

/**
 * Rewrite internal round-counter copy — including events persisted before the
 * backend switched to phase copy — into the user-facing run phase.
 */
function phaseCopy(value: string): string {
  return isRoundCounterCopy(value) ? RUN_PHASE_THINKING_COPY : value;
}

function displayTitle(event: RunProgressEvent): string {
  const payload = payloadOf(event);
  return phaseCopy(userCopy(payload.display_title))
    || phaseCopy(userCopy(event.label))
    || fallbackTitle(event);
}

function displaySummary(event: RunProgressEvent): string {
  const payload = payloadOf(event);
  const summary = userCopy(payload.display_summary) || userCopy(event.detail);
  return isRoundCounterCopy(summary) ? "" : summary;
}

function fallbackTitle(event: RunProgressEvent): string {
  const payload = payloadOf(event);
  const tool = cleanString(payload.tool);
  if (event.event_type === "agent_task_created") return "已整理任务";
  if (event.event_type === "agent_task_updated") return "已更新任务";
  if (event.event_type === "child_skill_started") return "正在调用能力";
  if (event.event_type === "child_skill_finished") return "能力调用完成";
  if (tool === "list_skills") return "查找合适的能力";
  if (tool === "run_skill") return "调用能力";
  if (event.event_type === "completed") return "已完成";
  if (event.status === "cancelled") return "已停止";
  if (event.status === "error" || event.status === "failed") return "未能完成";
  return "正在处理";
}

function normalizeStatus(status: unknown): AgentActivityStatus {
  const raw = cleanString(status).toLowerCase();
  if (raw === "cancelled") return "cancelled";
  if (["failed", "error", "blocked"].includes(raw)) return "failed";
  if (["success", "done", "completed", "succeeded"].includes(raw)) return "success";
  return "running";
}

function taskStatusLabel(status: string): string {
  return TASK_STATUS_LABELS[status] || status || "待处理";
}

function buildTasks(events: RunProgressEvent[], ended: boolean): {
  tasks: AgentActivityTask[];
  counts?: Record<string, number>;
} {
  const byId = new Map<string, AgentActivityTask>();
  let latestCounts: Record<string, number> | undefined;

  for (const event of events) {
    if (event.event_type !== "agent_task_created" && event.event_type !== "agent_task_updated") {
      continue;
    }
    const payload = payloadOf(event);
    const task = asRecord(payload.task);
    const taskId = cleanString(task.task_id) || cleanString(payload.task_id);
    const subject = userCopy(task.subject);
    if (!taskId || !subject) continue;

    const counts = asRecord(payload.counts);
    if (Object.keys(counts).length > 0) {
      latestCounts = Object.fromEntries(
        Object.entries(counts)
          .map(([key, value]) => [key, numberValue(value)])
          .filter((entry): entry is [string, number] => typeof entry[1] === "number"),
      );
    }

    const previous = byId.get(taskId);
    const status = cleanString(task.status) || "pending";
    const displayStatus = ended && status !== "completed" ? "incomplete" : status;
    byId.set(taskId, {
      taskId,
      subject,
      status,
      displayStatus,
      statusLabel: taskStatusLabel(displayStatus),
      updatedAt: cleanString(task.updated_at) || event.created_at,
      firstSeq: previous?.firstSeq ?? event.seq,
      lastSeq: event.seq,
    });
  }

  const tasks = Array.from(byId.values())
    .sort((left, right) => left.firstSeq - right.firstSeq || left.taskId.localeCompare(right.taskId, "zh-CN"));

  if (ended && tasks.length > 0) {
    const total = latestCounts?.total ?? tasks.length;
    const completed = latestCounts?.completed ?? tasks.filter((task) => task.status === "completed").length;
    return { tasks, counts: { total, completed, incomplete: Math.max(0, total - completed) } };
  }
  return { tasks, counts: latestCounts };
}

function buildDiscovery(events: RunProgressEvent[]): AgentActivityDiscovery | undefined {
  let discovery: AgentActivityDiscovery | undefined;

  for (const event of events) {
    const payload = payloadOf(event);
    if (cleanString(payload.tool) !== "list_skills") continue;

    const code = cleanString(payload.code);
    const count = numberValue(payload.total);
    const summary = displaySummary(event);
    const hasHostSummary = Boolean(summary);
    const isRepeatLimit = code === "list_skills_repeat_limit" || summary.includes("已有候选");
    const state: AgentActivityDiscovery["state"] = isRepeatLimit
      ? "limited"
      : event.status === "error" || event.event_type === "tool_call_failed"
        ? "failed"
        : event.event_type === "tool_call_started" || event.status === "running"
          ? "running"
          : "success";

    discovery = {
      state,
      title: state === "running"
        ? "正在查找合适的能力"
        : state === "limited"
          ? "已找到候选能力"
          : state === "failed"
            ? "查找能力未完成"
            : "已找到可用能力",
      summary: state === "limited"
        ? "正在从已有候选中选择"
        : hasHostSummary
          ? summary
          : count !== undefined
          ? `找到 ${count} 个可用能力`
          : summary || undefined,
      count,
      seq: event.seq,
    };
  }

  return discovery;
}

function parseMaterialRequirements(value: unknown): SkillMaterialRequirements | undefined {
  const raw = asRecord(value);
  if (!Array.isArray(raw.fields) || typeof raw.chat_prepare_supported !== 'boolean') return undefined;
  const constraints = asRecord(raw.file_constraints);
  return {
    description: userCopy(raw.description), category: userCopy(raw.category),
    fields: raw.fields.map(value => {
      const field = asRecord(value);
      return { label: userCopy(field.label) || '材料', type: cleanString(field.type), required: field.required === true, multiple: field.multiple === true };
    }),
    file_constraints: {
      ...(Array.isArray(constraints.accepts_file_types) ? { accepts_file_types: cleanStringArray(constraints.accepts_file_types) } : {}),
      ...(typeof constraints.requires_upload === 'boolean' ? { requires_upload: constraints.requires_upload } : {}),
      ...(typeof constraints.max_files_per_run === 'number' ? { max_files_per_run: constraints.max_files_per_run } : {}),
      ...(typeof constraints.max_file_size_mb === 'number' ? { max_file_size_mb: constraints.max_file_size_mb } : {}),
    },
    chat_prepare_supported: raw.chat_prepare_supported,
  };
}

function buildSelection(events: RunProgressEvent[]): AgentActivitySelection | undefined {
  let latest: AgentActivitySelection | undefined;
  for (const event of events) {
    const payload = payloadOf(event);
    const entryShell = asRecord(payload.entry_shell);
    const selection = Object.keys(entryShell).length > 0
      ? { reason: "confirmation_required", candidates: [entryShell] }
      : asRecord(payload.selection);
    const rawReason = cleanString(selection.reason);
    if (rawReason === 'no_match' && selection.composer_skill_mode === 'prepare'
      && selection.composer_intent === 'material_task' && Array.isArray(selection.candidates)
      && selection.candidates.length === 0) {
      latest = { reason: 'no_match', candidates: [], prepareMode: true, seq: event.seq };
      continue;
    }
    if (rawReason !== "ambiguous" && rawReason !== "confirmation_required") continue;
    const rawCandidates = Array.isArray(selection.candidates) ? selection.candidates : [];
    const candidates = rawCandidates.slice(0, 20).flatMap((value) => {
      const candidate = asRecord(value);
      const skillId = cleanString(candidate.skill_id);
      const skillVersionId = cleanString(candidate.skill_version_id);
      const name = userCopy(candidate.skill_name);
      const route = cleanString(candidate.execution_route);
      const shell = cleanString(candidate.preferred_entry_shell);
      const action = cleanString(candidate.action);
      const validatedTarget = asRecord(candidate.validated_target);
      const launchSummary = userCopy(candidate.launch_summary);
      const selectionSourceTurnId = cleanString(candidate.selection_source_turn_id);
      if (
        !skillId
        || !skillVersionId
        || !name
        || (action !== "inline" && action !== "dedicated")
        || Object.keys(validatedTarget).length === 0
        || !launchSummary
        || (route !== "child_run" && route !== "entry_shell")
      ) return [];
      const rawHandoff = asRecord(candidate.handoff_context);
      const parentRunId = cleanString(rawHandoff.parent_run_id);
      const parentSessionId = cleanString(rawHandoff.parent_session_id);
      const originalRequest = cleanString(rawHandoff.original_request);
      const handoffContext = action === "dedicated"
        && parentRunId
        && parentSessionId
        && originalRequest
        ? {
            parentRunId,
            parentSessionId,
            originalRequest,
            fileIds: cleanStringArray(rawHandoff.file_ids),
            referencedFileIds: cleanStringArray(rawHandoff.referenced_file_ids),
            selectedDocumentIds: cleanStringArray(rawHandoff.selected_document_ids),
            selectedCollectionIds: cleanStringArray(rawHandoff.selected_collection_ids),
          }
        : undefined;
      if (action === "dedicated" && !handoffContext && !candidate.material_requirements) return [];
      return [{
        skillId,
        skillVersionId,
        name,
        description: userCopy(candidate.description) || undefined,
        category: userCopy(candidate.category) || undefined,
        materialRequirements: parseMaterialRequirements(candidate.material_requirements),
        action,
        validatedTarget,
        launchSummary,
        warning: userCopy(candidate.warning) || undefined,
        handoffContext,
        executionRoute: route,
        preferredEntryShell: shell === "chat" || shell === "case_workspace" ? shell : undefined,
        selectionSourceTurnId: selectionSourceTurnId || undefined,
        ...(['request', 'previous_answer', 'artifact'].includes(String(asRecord(candidate.content_source).kind))
          ? { contentSourceKind: asRecord(candidate.content_source).kind as 'request' | 'previous_answer' | 'artifact' } : {}),
      } satisfies AgentActivitySelectionCandidate];
    });
    if (candidates.length === 0) continue;
    latest = { reason: rawReason, candidates, moreAvailable: selection.more_available === true, seq: event.seq,
      ...(selection.composer_skill_mode === 'prepare' || candidates.some(candidate => candidate.materialRequirements)
        ? { prepareMode: true } : {}),
    };
  }
  return latest;
}

function skillNameFromPayload(payload: Record<string, unknown>, fallback = "现有能力"): string {
  const args = asRecord(payload.args);
  return userCopy(payload.skill_name)
    || userCopy(args.skill_name)
    || userCopy(payload.display_summary)
    || userCopy(args.skill_id)
    || userCopy(payload.skill_id)
    || fallback;
}

function buildSkillCalls(events: RunProgressEvent[]): AgentActivitySkillCall[] {
  const byKey = new Map<string, AgentActivitySkillCall>();
  const hasChildSkillEvents = events.some(
    (event) => event.event_type === "child_skill_started" || event.event_type === "child_skill_finished",
  );

  for (const event of events) {
    const payload = payloadOf(event);
    const isChildEvent = event.event_type === "child_skill_started" || event.event_type === "child_skill_finished";
    const isRunSkillTool = !hasChildSkillEvents && cleanString(payload.tool) === "run_skill";
    if (!isChildEvent && !isRunSkillTool) continue;

    const key = cleanString(payload.child_run_id)
      || cleanString(payload.skill_id)
      || cleanString(asRecord(payload.args).skill_id)
      || cleanString(payload.skill_name)
      || `skill-${event.seq}`;
    const previous = byKey.get(key);
    const name = skillNameFromPayload(payload, previous?.name || "现有能力");
    const status = event.event_type === "child_skill_started" || event.event_type === "tool_call_started"
      ? "running"
      : normalizeStatus(cleanString(payload.status) || event.status);
    const detail = status === "failed"
      ? userCopy(event.detail) || userCopy(payload.error) || displaySummary(event)
      : "";

    byKey.set(key, {
      key,
      name,
      status,
      statusLabel: RUN_STATUS_LABELS[status],
      detail: detail || undefined,
      seq: event.seq,
    });
  }

  return Array.from(byKey.values()).sort((left, right) => left.seq - right.seq);
}

function buildNotices(
  events: RunProgressEvent[],
  incidents: ProtocolIncidentLedger,
  discovery?: AgentActivityDiscovery,
): AgentActivityNotice[] {
  const notices: AgentActivityNotice[] = [];
  const limitedSeq = discovery?.state === "limited" ? discovery.seq : -1;
  const hasTerminalResultFailure = events.some((event) => {
    const payload = payloadOf(event);
    return event.event_type === "terminal_result_failed"
      || cleanString(payload.terminal_reason) === "terminal_result_failed";
  });

  for (const event of events) {
    if (!["error", "failed", "blocked", "cancelled"].includes(cleanString(event.status))) continue;
    if (event.seq === limitedSeq) continue;
    const payload = payloadOf(event);
    if (
      hasTerminalResultFailure
      && (event.event_type === "failed" || event.event_type === "tool_call_failed")
    ) continue;
    // A recovered protocol incident is history, not a current problem.
    if (isRecoveredProtocolMarker(protocolIncidentMarkerFromEvent(event), incidents)) continue;
    const text = userCopy(event.detail) || displaySummary(event) || displayTitle(event);
    if (!text) continue;
    notices.push({
      tone: event.status === "cancelled" ? "warning" : "error",
      text,
      seq: event.seq,
    });
  }

  return notices.slice(-3);
}

function buildDeliveryRecovery(events: RunProgressEvent[]): AgentActivityDeliveryRecovery | undefined {
  let latest: AgentActivityDeliveryRecovery | undefined;
  for (const event of events) {
    if (
      event.event_type !== "child_artifact_delivery_failed"
      && event.event_type !== "artifact_delivery_recovered"
    ) continue;
    const childRunId = cleanString(payloadOf(event).child_run_id);
    if (!childRunId) continue;
    latest = {
      childRunId,
      status: event.event_type === "artifact_delivery_recovered" ? "recovered" : "failed",
    };
  }
  return latest;
}

function buildSteps(events: RunProgressEvent[]): AgentActivityStep[] {
  return events
    .map((event) => {
      const title = displayTitle(event);
      const summary = displaySummary(event);
      const copy = event.event_type === "source_qa_progress"
        ? sourceQaStepCopy(title, summary) : { title, summary };
      return {
        seq: event.seq,
        title: copy.title,
        summary: copy.summary || undefined,
        durationMs: typeof event.payload?.elapsed_ms === "number" && Number.isFinite(event.payload.elapsed_ms) && event.payload.elapsed_ms >= 0 ? event.payload.elapsed_ms : undefined,
        status: event.status,
      };
    })
    .filter((step) => step.title && step.title !== "正在处理");
}

function sourceQaStepCopy(title: string, summary: string): { title: string; summary: string } {
  // Stored events are replayed verbatim by the backend. Translate only their visible copy.
  if (title === "校验来源与准备发布") {
    return { title: "核对引用是否出自所选资料", summary: "" };
  }
  if (title === "开始检索资料" && summary === "仅展示实际执行记录；本模式无独立模型核查。") {
    return { title, summary: "" };
  }
  if (title === "读取已认准的资料") {
    return { title: "读取选中的原文", summary };
  }
  if (title === "生成调用结束" && summary === "完整接收") {
    return { title: "已收到回答内容", summary: "" };
  }
  if (title === "生成调用结束" && summary === "响应未完整接收") {
    return { title: "回答内容未收全", summary: "" };
  }
  if (summary === "资料问答未执行独立模型核查。" || summary === "未独立模型核查") {
    return { title, summary: "" };
  }
  const candidates = /^取得 (\d+) 个候选定位；尚不等于已读来源。$/.exec(summary);
  if (candidates) return { title, summary: `找到 ${candidates[1]} 处可能相关的原文位置` };

  const reading = /^(?:本次)?交付 (\d+) 个来源单元；累计读取 \d+ 字节。(.*)$/s.exec(summary);
  if (reading) {
    return { title, summary: `已读取 ${reading[1]} 处原文${reading[2] ? ` · ${reading[2]}` : ""}` };
  }
  if (title === "同级来源读取结果") {
    const siblings = /^交付 (\d+) 个同级单元；仍未读 (\d+) 个。(.*)$/s.exec(summary);
    if (siblings) {
      const unread = Number(siblings[2]) > 0 ? `，另有 ${siblings[2]} 处未读` : "";
      return { title: "补读相关段落", summary: `已补读 ${siblings[1]} 处原文${unread}${siblings[3] ? ` · ${siblings[3]}` : ""}` };
    }
    return { title: "补读相关段落", summary };
  }
  return { title, summary };
}

function chooseSubtitle(params: {
  status: AgentActivityStatus;
  awaitingUserSelection: boolean;
  tasks: AgentActivityTask[];
  counts?: Record<string, number>;
  discovery?: AgentActivityDiscovery;
  selection?: AgentActivitySelection;
  skillCalls: AgentActivitySkillCall[];
  notices: AgentActivityNotice[];
  latestStep?: AgentActivityStep;
}): string {
  const runningSkill = [...params.skillCalls].reverse().find((call) => call.status === "running");
  if (runningSkill && params.status === "running") return `正在调用：${runningSkill.name}`;
  const failedSkill = [...params.skillCalls].reverse().find((call) => call.status === "failed");
  if (failedSkill && params.status === "failed") return failedSkill.detail || `${failedSkill.name} 未完成`;
  if (params.awaitingUserSelection) return "等待你选择能力";
  if (params.discovery?.state === "running") return params.discovery.title;
  if (params.discovery?.state === "limited") return params.discovery.summary || "正在从已有候选中选择";
  if (params.discovery?.state === "success" && params.discovery.summary) return params.discovery.summary;
  if (params.notices.length > 0 && params.status !== "success") return params.notices[params.notices.length - 1].text;

  const total = numberValue(params.counts?.total) ?? params.tasks.length;
  const completed = numberValue(params.counts?.completed) ?? params.tasks.filter((task) => task.status === "completed").length;
  if (total > 0) {
    const incomplete = numberValue(params.counts?.incomplete) ?? 0;
    return `${completed}/${total} 项已完成${incomplete > 0 ? ` · ${incomplete} 项未完成` : ""}`;
  }

  if (params.status === "success") return "请求已处理完成";
  if (params.status === "cancelled") return "已停止处理，已有结果仍会保留";
  if (params.latestStep?.summary) return params.latestStep.summary;
  if (params.latestStep?.title) return params.latestStep.title;
  return "正在准备";
}

/**
 * What the run actually did decides the label: a run that discovered, offered
 * or called capabilities is task handling, not answer verification.
 */
export function agentActivityModeLabel(view: AgentActivityView, mode?: "source_qa", taskRoute = false): string {
  if (mode === "source_qa") return "资料问答";
  return taskRoute || view.awaitingUserSelection || view.selection || view.discovery || view.skillCalls.length > 0
    ? "任务处理"
    : "回答与核对";
}

export function buildAgentActivityView(
  runProgress?: RunProgressState | null,
  options: { isComplete?: boolean; mode?: "source_qa" } = {},
): AgentActivityView {
  const events = runProgress?.events ?? [];
  const sourceQa = options.mode === "source_qa";
  const discovery = buildDiscovery(events);
  const selection = buildSelection(events);
  const deliveryRecovery = buildDeliveryRecovery(events);
  const skillCalls = buildSkillCalls(events);
  const steps = buildSteps(events);
  const latestStep = steps[steps.length - 1];

  const status = deliveryRecovery?.status === "failed" ? "failed" : normalizeStatus(
    runProgress?.status
      || (options.isComplete ? "success" : undefined)
      || events[events.length - 1]?.status,
  );
  const { tasks, counts } = buildTasks(events, status !== "running" || options.isComplete === true);
  const incidents = buildProtocolIncidentLedger({ events });
  const notices = status === "success" ? [] : buildNotices(events, incidents, discovery);
  const awaitingUserSelection = status === "success" && Boolean(selection);
  const compact = !sourceQa && status === "success" && !awaitingUserSelection && tasks.length === 0 && !discovery && !selection && skillCalls.length === 0 && notices.length === 0;
  const title = selection?.reason === 'no_match' ? '暂无可用能力' : awaitingUserSelection
    ? "等待选择能力"
    : status === "running"
    ? "正在处理你的请求"
    : status === "success"
      ? "已完成"
      : status === "cancelled"
        ? "已停止"
        : "未能完成";
  const subtitle = chooseSubtitle({
    status,
    awaitingUserSelection,
    tasks,
    counts,
    discovery,
    selection,
    skillCalls,
    notices,
    latestStep,
  });

  return {
    status,
    awaitingUserSelection,
    title: sourceQa ? "资料问答执行过程" : title,
    subtitle: sourceQa ? "" : subtitle,
    badgeLabel: awaitingUserSelection ? "等待选择" : RUN_STATUS_LABELS[status],
    compact,
    tasks,
    taskCounts: counts,
    discovery,
    selection,
    deliveryRecovery,
    skillCalls,
    notices,
    steps,
  };
}

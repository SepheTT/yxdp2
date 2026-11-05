import {
  buildAgentActivityView,
  type AgentActivitySelection,
  type AgentActivitySelectionCandidate,
} from "@/components/chat/agentActivity";
import type { PendingFirstTurn } from "@/components/chat/first-turn";
import {
  API_BASE,
  ApiRequestError,
  userHeaders,
  type ChatSession,
} from "@/lib/api";
import type { RunProgressState } from "@/lib/run-progress";

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value)
    ? value as Record<string, unknown>
    : {};
}

export function currentCapabilitySelection(
  messages: readonly unknown[],
  runProgressByToolCall: Record<string, RunProgressState>,
): AgentActivitySelection | null {
  const lastMessage = asRecord(messages[messages.length - 1]);
  if (lastMessage.role !== "assistant") return null;

  const parts = Array.isArray(lastMessage.parts) ? lastMessage.parts : [];
  let latest: AgentActivitySelection | null = null;
  for (const rawPart of parts) {
    const part = asRecord(rawPart);
    if (part.type !== "tool-invocation") continue;
    const invocation = asRecord(part.toolInvocation);
    const toolCallId = typeof invocation.toolCallId === "string"
      ? invocation.toolCallId.trim()
      : "";
    if (!toolCallId) continue;
    const progress = runProgressByToolCall[toolCallId];
    if (!progress) continue;
    const activity = buildAgentActivityView(progress, {
      isComplete: progress.status !== "running",
    });
    if (activity.awaitingUserSelection && activity.selection) latest = activity.selection;
  }
  return latest;
}

export function terminalRunIdNeedingHydration(
  runProgressByToolCall: Record<string, RunProgressState>,
  hydratedRunIds: ReadonlySet<string>,
): string | null {
  const progress = Object.values(runProgressByToolCall).at(-1);
  if (
    !progress?.runId
    || progress.status === "running"
    || hydratedRunIds.has(progress.runId)
  ) return null;
  return progress.runId;
}

export function canApplyTerminalHistoryHydration(
  chatStatus: string,
  userStopped: boolean,
): boolean {
  return chatStatus !== "submitted" && chatStatus !== "streaming" && !userStopped;
}

export function parseCapabilitySelectionOrdinal(input: string): number | null {
  const value = String(input || "").trim();
  const ordinal = "(20|1[0-9]|[1-9])";
  const patterns = [
    new RegExp(`^${ordinal}$`),
    new RegExp(`^第\\s*${ordinal}\\s*个$`),
    new RegExp(`^选\\s*${ordinal}$`),
    new RegExp(`^选\\s*第\\s*${ordinal}\\s*个$`),
    new RegExp(`^选择\\s*第\\s*${ordinal}\\s*个$`),
  ];
  for (const pattern of patterns) {
    const match = pattern.exec(value);
    if (match) return Number(match[1]);
  }
  return null;
}

export function capabilitySelectionCandidateForOrdinal(
  input: string,
  selection?: AgentActivitySelection | null,
): AgentActivitySelectionCandidate | null {
  const ordinal = parseCapabilitySelectionOrdinal(input);
  if (ordinal === null || !selection) return null;
  return selection.candidates[ordinal - 1] ?? null;
}

/** Ordinary composer selections prepare the shared formal launch, without a Pi child. */
export function capabilitySelectionNeedsMaterials(candidate: AgentActivitySelectionCandidate): boolean {
  return !['previous_answer', 'artifact'].includes(candidate.contentSourceKind || '')
    && (candidate.action === 'inline' || candidate.validatedTarget.kind === 'run_page');
}

export function capabilitySelectionCandidateLabel(
  candidate: AgentActivitySelectionCandidate,
  index: number,
): string {
  const summary = candidate.action === "dedicated" ? "打开该能力继续" : candidate.launchSummary;
  return `${index + 1}. ${candidate.name} · ${summary}`;
}

export function dedicatedCapabilityClientRequestId(
  candidate: AgentActivitySelectionCandidate,
): string {
  const parentRunId = candidate.handoffContext?.parentRunId ?? "";
  return `capability-${parentRunId}:${candidate.skillId}`.slice(0, 128);
}

export function shouldIgnoreCapabilitySelectionStop(
  clickDetail: number,
  selectionSubmitting: boolean,
): boolean {
  return selectionSubmitting && clickDetail > 1;
}

export function guardCapabilitySelectionSubmit(
  selectionSubmitting: boolean,
  preventDefault: () => void,
): boolean {
  if (!selectionSubmitting) return false;
  preventDefault();
  return true;
}

type CapabilitySelectionSubmissionLock = {
  current: boolean;
};

type CapabilitySelectionUserMessage = {
  role: "user";
  content: string;
};

export type FreshDedicatedSkillTaskRequest = {
  skill_id: string;
  skill_version_id: string;
  client_request_id: string;
  original_request: string;
  file_ids: string[];
  referenced_file_ids: string[];
  selected_document_ids: string[];
  selected_collection_ids: string[];
  parent_run_id: string;
  parent_session_id: string;
  validated_target: Record<string, unknown>;
  archive_existing_active: boolean;
};

export type FreshDedicatedSkillTaskResponse = {
  session: ChatSession;
  session_id: string;
  replayed: boolean;
  navigation_href: string;
  warnings: string[];
  first_turn: PendingFirstTurn;
};

export async function createFreshDedicatedSkillTask(
  body: FreshDedicatedSkillTaskRequest,
): Promise<FreshDedicatedSkillTaskResponse> {
  const response = await fetch(`${API_BASE}/chat/pinned-sessions/fresh`, {
    method: "POST",
    headers: { "Content-Type": "application/json", ...userHeaders() },
    body: JSON.stringify(body),
  });
  const payload = await response.json().catch(() => null) as ({
    success?: boolean;
    data?: FreshDedicatedSkillTaskResponse;
    error?: { code?: string; message?: string } | null;
    detail?: unknown;
  } & Partial<FreshDedicatedSkillTaskResponse>) | null;
  const created = payload?.data ?? (
    payload && typeof payload.session_id === "string"
      ? payload as FreshDedicatedSkillTaskResponse
      : null
  );
  if (!response.ok || payload?.success === false || !created) {
    throw new ApiRequestError(
      response.status,
      payload?.error?.message || response.statusText || "request failed",
      payload?.error?.code,
      typeof payload?.detail === "string" ? payload.detail : undefined,
      payload?.detail,
    );
  }
  return created;
}

export type CapabilitySelectionDispatcherOptions = {
  status: string;
  lock: CapabilitySelectionSubmissionLock;
  setSubmitting: (value: boolean) => void;
  clearInput: () => void;
  append: (
    message: CapabilitySelectionUserMessage,
    options: { body: {
      composer_skill_mode?: null;
      requested_skill_id: string;
      requested_skill_version_id: string;
      selection_source_turn_id: string;
    } },
  ) => Promise<unknown>;
  confirmDedicated: (message: string) => boolean;
  createDedicatedTask: (
    request: FreshDedicatedSkillTaskRequest,
  ) => Promise<FreshDedicatedSkillTaskResponse>;
  persistFirstTurn: (sessionId: string, pending: PendingFirstTurn) => void;
  navigate: (href: string) => void;
  onError?: (error: unknown) => void;
};

export function dispatchCapabilityNativeSelection(
  selectionSourceTurnId: string,
  options: Pick<CapabilitySelectionDispatcherOptions, "status" | "lock" | "setSubmitting" | "clearInput" | "onError"> & {
    append: (message: CapabilitySelectionUserMessage, options: { body: {
      selection_source_turn_id: string;
      capability_selection_decision: "native";
    } }) => Promise<unknown>;
  },
): boolean {
  if (!selectionSourceTurnId || options.status !== "ready" || options.lock.current) return false;
  options.lock.current = true;
  options.setSubmitting(true);
  options.clearInput();
  const release = () => {
    options.lock.current = false;
    options.setSubmitting(false);
  };
  try {
    void options.append(
      { role: "user", content: "都不用，直接处理" },
      { body: { selection_source_turn_id: selectionSourceTurnId, capability_selection_decision: "native" } },
    ).catch((error) => options.onError?.(error)).finally(release);
    return true;
  } catch (error) {
    release();
    options.onError?.(error);
    return false;
  }
}

/** A one-object table skill reads entered text only; files the user attached go to its "·表格批量" entry. */
function tableBatchEntryForFiles(candidate: AgentActivitySelectionCandidate): string | null {
  const entry = candidate.validatedTarget.table_batch_entry;
  return typeof entry === "string" && candidate.handoffContext?.fileIds.length ? entry : null;
}

/** The host-owned product entry of a dedicated candidate; only same-origin paths. */
export function dedicatedCapabilityEntryHref(candidate: AgentActivitySelectionCandidate): string | null {
  const batchEntry = tableBatchEntryForFiles(candidate);
  const rawEntry = batchEntry ?? candidate.validatedTarget.product_entry;
  const entry = typeof rawEntry === "string" ? rawEntry.replace(/^(\/skills\/[^/?]+)\/chat(?=\?|$)/, "$1/run") : rawEntry;
  if (typeof entry !== "string" || !entry.startsWith("/") || entry.startsWith("//")) return null;
  // A run page takes one input file; carry the file the user attached in Chat.
  const fileId = batchEntry || candidate.validatedTarget.kind === "run_page" ? candidate.handoffContext?.fileIds[0] : undefined;
  const [path, query = ""] = entry.split("?");
  const params = new URLSearchParams(query);
  if (!params.has("skill_version_id") && !params.has("version_id") && candidate.skillVersionId) params.set("skill_version_id", candidate.skillVersionId);
  if (fileId) params.set("file_id", fileId);
  return params.size ? `${path}?${params.toString().replace(/\+/g, "%20")}` : path;
}

export function dispatchCapabilitySelection(
  candidate: AgentActivitySelectionCandidate,
  visibleUserMessage: string,
  options: CapabilitySelectionDispatcherOptions,
): boolean {
  if (options.status !== "ready" || options.lock.current) return false;

  options.lock.current = true;
  options.setSubmitting(true);
  options.clearInput();

  const release = () => {
    options.lock.current = false;
    options.setSubmitting(false);
  };

  const handoff = candidate.handoffContext;
  if (candidate.action === "dedicated" && candidate.validatedTarget.kind === "pinned_skill_chat" && handoff
    && !tableBatchEntryForFiles(candidate)) {
    // The capability's own chat would reopen its latest session without this
    // turn's request and files; after the user confirms, hand both to a fresh task.
    const warning = candidate.warning || "将新建该能力的任务并带上本次问题和附件；该能力原有进行中的任务会归档，记录保留。";
    if (!options.confirmDedicated(`${warning}\n\n是否继续？`)) {
      release();
      return false;
    }
    void options.createDedicatedTask({
      skill_id: candidate.skillId,
      skill_version_id: candidate.skillVersionId,
      client_request_id: dedicatedCapabilityClientRequestId(candidate),
      original_request: handoff.originalRequest,
      file_ids: handoff.fileIds,
      referenced_file_ids: handoff.referencedFileIds,
      selected_document_ids: handoff.selectedDocumentIds,
      selected_collection_ids: handoff.selectedCollectionIds,
      parent_run_id: handoff.parentRunId,
      parent_session_id: handoff.parentSessionId,
      validated_target: candidate.validatedTarget,
      archive_existing_active: true,
    }).then((created) => {
      options.persistFirstTurn(created.session_id, created.first_turn);
      options.navigate(created.navigation_href);
    }).catch((error) => {
      release();
      options.onError?.(error);
    });
    return true;
  }

  if (candidate.action === "dedicated") {
    // Other dedicated targets (run page, case workspace, a table batch for files) open their own entry.
    release();
    const href = dedicatedCapabilityEntryHref(candidate);
    if (!href) {
      options.onError?.(new Error("dedicated_capability_entry_missing"));
      return false;
    }
    try {
      options.navigate(href);
      return true;
    } catch (error) {
      options.onError?.(error);
      return false;
    }
  }

  if (!candidate.selectionSourceTurnId) {
    release();
    options.onError?.(new Error("selection_source_turn_id_missing"));
    return false;
  }

  try {
    void options.append(
      { role: "user", content: visibleUserMessage },
      {
        body: {
          ...(['previous_answer', 'artifact'].includes(candidate.contentSourceKind || '') ? { composer_skill_mode: null } : {}),
          requested_skill_id: candidate.skillId,
          requested_skill_version_id: candidate.skillVersionId,
          selection_source_turn_id: candidate.selectionSourceTurnId,
        },
      },
    ).catch((error) => {
      options.onError?.(error);
    }).finally(release);
    return true;
  } catch (error) {
    release();
    options.onError?.(error);
    return false;
  }
}

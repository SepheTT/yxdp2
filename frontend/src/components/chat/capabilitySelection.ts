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

export function capabilitySelectionCandidateLabel(
  candidate: AgentActivitySelectionCandidate,
  index: number,
): string {
  return `${index + 1}. ${candidate.name} · ${candidate.launchSummary}`;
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
    options: { body: { requested_skill_id: string; requested_skill_version_id: string } },
  ) => Promise<unknown>;
  confirmDedicated: (message: string) => boolean;
  createDedicatedTask: (
    request: FreshDedicatedSkillTaskRequest,
  ) => Promise<FreshDedicatedSkillTaskResponse>;
  persistFirstTurn: (sessionId: string, pending: PendingFirstTurn) => void;
  navigate: (href: string) => void;
  onError?: (error: unknown) => void;
};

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

  if (candidate.action === "dedicated") {
    const handoff = candidate.handoffContext;
    const targetKind = typeof candidate.validatedTarget.kind === "string"
      ? candidate.validatedTarget.kind
      : "";
    if (!handoff) {
      release();
      options.onError?.(new Error("dedicated_handoff_context_missing"));
      return false;
    }
    const warning = candidate.warning || "将在新的专用任务中继续。";
    if (!options.confirmDedicated(`${warning}\n\n是否继续？`)) {
      release();
      return false;
    }
    if (targetKind === "case_workspace") {
      const href = typeof candidate.validatedTarget.product_entry === "string"
        ? candidate.validatedTarget.product_entry
        : "";
      if (!href) {
        release();
        options.onError?.(new Error("dedicated_case_target_missing"));
        return false;
      }
      try {
        options.navigate(href);
        return true;
      } catch (error) {
        release();
        options.onError?.(error);
        return false;
      }
    }
    if (targetKind !== "pinned_skill_chat") {
      release();
      options.onError?.(new Error("dedicated_target_unsupported"));
      return false;
    }
    try {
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
    } catch (error) {
      release();
      options.onError?.(error);
      return false;
    }
  }

  try {
    void options.append(
      { role: "user", content: visibleUserMessage },
      {
        body: {
          requested_skill_id: candidate.skillId,
          requested_skill_version_id: candidate.skillVersionId,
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

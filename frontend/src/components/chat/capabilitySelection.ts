import {
  buildAgentActivityView,
  type AgentActivitySelection,
  type AgentActivitySelectionCandidate,
} from "@/components/chat/agentActivity";
import { getSkillPrimaryRunHref } from "@/lib/skill-launch";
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
  return `${index + 1}. ${candidate.name}`;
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

export type CapabilitySelectionDispatcherOptions = {
  status: string;
  lock: CapabilitySelectionSubmissionLock;
  setSubmitting: (value: boolean) => void;
  clearInput: () => void;
  append: (
    message: CapabilitySelectionUserMessage,
    options: { body: { requested_skill_id: string } },
  ) => Promise<unknown>;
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

  if (candidate.executionRoute === "entry_shell") {
    try {
      options.navigate(
        getSkillPrimaryRunHref(candidate.skillId, candidate.preferredEntryShell),
      );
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
      { body: { requested_skill_id: candidate.skillId } },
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

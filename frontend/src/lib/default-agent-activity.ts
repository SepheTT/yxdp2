import type { RunSkillResultPayload } from "./run-skill-artifacts";
import type { RunProgressState } from "./run-progress";

function unsafeActivityStatus(value: unknown): boolean {
  const status = String(value || "").trim().toLowerCase();
  return ["error", "failed", "blocked", "cancelled", "stuck", "warning", "warn"].includes(status);
}

function hasSignal(value: unknown): boolean {
  if (Array.isArray(value)) return value.length > 0;
  if (typeof value === "string") return value.trim().length > 0;
  if (typeof value === "boolean") return value;
  if (typeof value === "number") return Number.isFinite(value) && value > 0;
  return value !== null && value !== undefined;
}

function hasWarningPayload(payload: Record<string, unknown>): boolean {
  return hasSignal(payload.warning) || hasSignal(payload.warn) || hasSignal(payload.warnings);
}

export function isSafeToCompactDefaultAgentActivity(params: {
  runProgress?: RunProgressState;
  parsedResult: RunSkillResultPayload | null;
  isComplete: boolean;
}): boolean {
  if (!params.isComplete) return false;

  const parsed = params.parsedResult as (RunSkillResultPayload & Record<string, unknown>) | null;
  if (hasSignal(parsed?.warnings)) return false;
  if (hasSignal(parsed?.blocked)) return false;
  if (typeof parsed?.error === "string" && parsed.error.trim()) return false;
  if (typeof parsed?.error_text === "string" && parsed.error_text.trim()) return false;

  const progress = params.runProgress;
  if (progress?.status && unsafeActivityStatus(progress.status)) return false;

  for (const event of progress?.events ?? []) {
    if (unsafeActivityStatus(event.status) || unsafeActivityStatus(event.event_type)) return false;
    const payload = event.payload ?? {};
    if (unsafeActivityStatus(payload.status) || unsafeActivityStatus(payload.state)) return false;
    if (hasWarningPayload(payload)) return false;
    if (typeof payload.error === "string" && payload.error.trim()) return false;
    if (typeof payload.error_text === "string" && payload.error_text.trim()) return false;
  }

  return true;
}

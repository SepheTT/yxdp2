import type { CaseReviewReportV1, ExternalRunResult } from "@/lib/api";

const REDACTED_KEYS = new Set(["markdown", "storage_key", "stored_path"]);

export function sanitizeExternalResultForDisplay(value: unknown): unknown {
  if (Array.isArray(value)) {
    return value.map((item) => sanitizeExternalResultForDisplay(item));
  }
  if (value && typeof value === "object") {
    const next: Record<string, unknown> = {};
    for (const [key, item] of Object.entries(value as Record<string, unknown>)) {
      if (REDACTED_KEYS.has(key.toLowerCase())) continue;
      next[key] = sanitizeExternalResultForDisplay(item);
    }
    return next;
  }
  return value;
}

export function externalResultDebugString(result: ExternalRunResult | null | undefined): string {
  return JSON.stringify(sanitizeExternalResultForDisplay(result ?? {}), null, 2);
}

export function caseReviewCountEntries(result: CaseReviewReportV1): Array<[string, unknown]> {
  const counts = result.counts;
  if (!counts || typeof counts !== "object" || Array.isArray(counts)) return [];
  return Object.entries(counts).filter(([, value]) => value !== undefined && value !== null);
}

export function caseReviewActionableFindings(result: CaseReviewReportV1): Array<Record<string, unknown>> {
  return Array.isArray(result.actionable_findings)
    ? result.actionable_findings.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item))
    : [];
}

export function evidenceItems(finding: Record<string, unknown>): Array<Record<string, unknown>> {
  const raw = finding.evidence;
  return Array.isArray(raw)
    ? raw.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item))
    : [];
}

export function displayText(value: unknown): string {
  if (value === null || value === undefined || value === "") return "-";
  if (typeof value === "string" || typeof value === "number" || typeof value === "boolean") {
    return String(value);
  }
  return JSON.stringify(value);
}

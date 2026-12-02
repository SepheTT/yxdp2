import type {ResultStatus} from './result-visibility';

export type RunResultKind = "check" | "other" | "unknown";

const statusMeta = {
  running: { label: "进行中", variant: "info" },
  issue: { label: "有问题", variant: "danger" },
  unfinished: { label: "未完成", variant: "warning" },
  manual: { label: "需人工核对", variant: "warning" },
  clear: { label: "未见问题", variant: "success" },
  completed: { label: "已完成", variant: "secondary" },
} as const;

export type RunResultStatusKey = keyof typeof statusMeta;
export type RunResultStatusFilter = RunResultStatusKey | "attention";
export type RunStatusLabels = Partial<Record<RunResultStatusKey, string>>;

export function runResultStatusOptions(labels?: RunStatusLabels) {
  return (Object.keys(statusMeta) as RunResultStatusKey[])
    .map(value => ({ value, label: runStatusLabel(value, labels) }));
}

export function runStatusLabel(value: RunResultStatusKey, labels?: RunStatusLabels) {
  return labels?.[value] || statusMeta[value].label;
}

export function defaultCheckStatusLabel(status: ResultStatus) {
  if (status === 'not_applicable') return '不适用';
  if (status === 'out_of_scope') return '范围外';
  const key = {issue: 'issue', no_concern: 'clear', manual_required: 'manual', not_checked: 'unfinished'} as const;
  return runStatusLabel(key[status]);
}

export function isRunResultStatusKey(value: unknown): value is RunResultStatusKey {
  return typeof value === "string" && Object.prototype.hasOwnProperty.call(statusMeta, value);
}

export type RunResultFacts = {
  kind: RunResultKind;
  /** Processing must come from the live run or a verified active child, never a saved summary alone. */
  state: "processing" | "incomplete" | "coverage_unknown" | "complete" | "unknown";
  /** At least one issue cleared the existing visibility and evidence checks. */
  has_issues?: boolean;
  needs_manual?: boolean;
  can_claim_clear?: boolean;
  summary?: string;
  status_key?: RunResultStatusKey | null;
  labels?: RunStatusLabels;
};

export type RunResultStatusInput = {
  status: string | null | undefined;
  result_status_facts?: RunResultFacts | null;
  result_kind?: "check" | "document" | "other";
};

export type RunResultStatus = {
  label: string;
  variant: typeof statusMeta[RunResultStatusKey]['variant'];
  detailNote?: "这次没有记录检查结论";
};

const activeStatuses = new Set([
  "pending", "enqueueing", "queued", "running", "retrying", "cancel_requested", "cancelling",
]);
const successfulStatuses = new Set(["success", "succeeded", "done", "completed"]);
const interruptedStatuses = new Set([
  "failed", "error", "cancelled", "stopped", "blocked", "partial_failed", "interrupted",
]);

const platformStateLabels = new Set([
  "进行中", "检查中", "运行中", "有问题", "没跑完", "没查完", "没查成", "未完成", "检查未完成",
  "需人工", "需人工核对", "需人工确认", "待人工判断", "未见问题", "未见可疑", "未发现问题", "无问题", "正常", "已完成",
]);

export function isPlatformResultState(label: string | null | undefined): boolean {
  return label != null && platformStateLabels.has(label.trim());
}

export function additionalCheckNote(incomplete: boolean, needsManual: boolean, labels?: RunStatusLabels): string {
  return [incomplete && `部分${runStatusLabel('unfinished', labels)}`,
    needsManual && `部分${runStatusLabel('manual', labels)}`].filter(Boolean).join("、");
}

export function getRunResultStatusKey({ status, result_status_facts: facts }: RunResultStatusInput): RunResultStatusKey | null {
  if (facts?.status_key !== undefined) return facts.status_key;
  // Older payloads and lifecycle-only surfaces may have no saved badge key.
  if (!status) return null;
  const active = activeStatuses.has(status);
  const successful = successfulStatuses.has(status);
  const interrupted = interruptedStatuses.has(status);
  if (!active && !successful && !interrupted) return null;

  if (active || facts?.state === "processing") {
    return "running";
  }
  if (facts?.kind === "check" && facts.has_issues === true) {
    return "issue";
  }
  if (interrupted || facts?.state === "incomplete") {
    return "unfinished";
  }
  if (facts?.needs_manual === true || facts?.kind === "check" && facts.state === "coverage_unknown") {
    return "manual";
  }
  if (facts?.kind === "check" && facts.state === "complete" && facts.can_claim_clear === true) {
    return "clear";
  }
  return "completed";
}

export function getRunResultStatus(run: RunResultStatusInput): RunResultStatus | null {
  const key = getRunResultStatusKey(run);
  if (!key) return null;
  if (key !== "completed") return { ...statusMeta[key], label: runStatusLabel(key, run.result_status_facts?.labels) };
  const { result_status_facts: facts, result_kind } = run;
  if (facts?.kind === "other" && facts.state === "complete") {
    return { label: "已完成", variant: "success" };
  }
  return facts?.kind === "check" || (!facts || facts.kind === "unknown") && result_kind === "check"
    ? { label: "已完成", variant: "secondary", detailNote: "这次没有记录检查结论" }
    : { label: "已完成", variant: "secondary" };
}

export function getRunResultSummary(run: RunResultStatusInput): string | undefined {
  const key = getRunResultStatusKey(run);
  if (key === "issue" || key === "manual" || key === "unfinished") {
    return run.result_status_facts?.summary;
  }
}

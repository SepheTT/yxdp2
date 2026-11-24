export type RunResultKind = "check" | "other" | "unknown";

export type RunResultFacts = {
  kind: RunResultKind;
  /** Processing must come from the live run or a verified active child, never a saved summary alone. */
  state: "processing" | "incomplete" | "coverage_unknown" | "complete" | "unknown";
  /** At least one issue cleared the existing visibility and evidence checks. */
  has_issues?: boolean;
  needs_manual?: boolean;
  can_claim_clear?: boolean;
};

export type RunResultStatusInput = {
  status: string | null | undefined;
  result_status_facts?: RunResultFacts | null;
};

export type RunResultStatus = (
  | { label: "进行中"; variant: "info" }
  | { label: "有问题"; variant: "danger" }
  | { label: "没跑完" | "需人工"; variant: "warning" }
  | { label: "未见问题" | "已完成"; variant: "success" }
  | { label: "已完成"; variant: "secondary" }
) & { detailNote?: "这次没有记录检查结论" };

const activeStatuses = new Set([
  "pending", "enqueueing", "queued", "running", "retrying", "cancel_requested", "cancelling",
]);
const successfulStatuses = new Set(["success", "succeeded", "done", "completed"]);
const interruptedStatuses = new Set([
  "failed", "error", "cancelled", "stopped", "blocked", "partial_failed", "interrupted",
]);

export function getRunResultStatus({ status, result_status_facts: facts }: RunResultStatusInput): RunResultStatus | null {
  if (!status) return null;
  const active = activeStatuses.has(status);
  const successful = successfulStatuses.has(status);
  const interrupted = interruptedStatuses.has(status);
  if (!active && !successful && !interrupted) return null;

  if (active || facts?.state === "processing") {
    return { label: "进行中", variant: "info" };
  }
  if (facts?.kind === "check" && facts.has_issues === true) {
    return { label: "有问题", variant: "danger" };
  }
  if (interrupted || facts?.state === "incomplete") {
    return { label: "没跑完", variant: "warning" };
  }
  if (facts?.kind === "check") {
    if (facts.needs_manual === true || facts.state === "coverage_unknown") {
      return { label: "需人工", variant: "warning" };
    }
    if (facts.state === "complete" && facts.can_claim_clear === true) {
      return { label: "未见问题", variant: "success" };
    }
  }
  if (facts?.kind === "other" && facts.state === "complete") {
    return { label: "已完成", variant: "success" };
  }
  return facts?.kind === "other"
    ? { label: "已完成", variant: "secondary" }
    : { label: "已完成", variant: "secondary", detailNote: "这次没有记录检查结论" };
}

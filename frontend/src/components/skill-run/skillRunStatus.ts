import type { RunStatus } from "@/lib/api";
import { getStatusLabelMeta } from "@/lib/i18n/status-map";
import { CheckCircle2, CircleAlert, CircleSlash2, Clock3, Loader2, ShieldAlert, type LucideIcon, XCircle } from "lucide-react";

export type SkillRunStatusMeta = {
  badge: "secondary" | "info" | "success" | "danger" | "warning";
  label: string;
  order: number;
  icon: LucideIcon;
};

export type ReviewDetailStatusColor =
  | "default"
  | "processing"
  | "success"
  | "error"
  | "warning";

const DEFAULT_STATUS_META: SkillRunStatusMeta = {
  badge: "secondary",
  label: "未知状态",
  order: Number.MAX_SAFE_INTEGER,
  icon: CircleAlert,
};

export const SKILL_RUN_STATUS_META: Record<RunStatus, SkillRunStatusMeta> = {
  enqueueing: { badge: "secondary", label: "排队中", order: 0, icon: Clock3 },
  queued: { badge: "secondary", label: "排队中", order: 1, icon: Clock3 },
  running: { badge: "info", label: "运行中", order: 2, icon: Loader2 },
  cancel_requested: { badge: "warning", label: "取消中", order: 3, icon: Clock3 },
  success: { badge: "success", label: "成功", order: 4, icon: CheckCircle2 },
  partial_failed: { badge: "warning", label: "部分失败", order: 5, icon: CircleAlert },
  blocked: { badge: "warning", label: "阻断", order: 6, icon: ShieldAlert },
  failed: { badge: "danger", label: "失败", order: 7, icon: XCircle },
  cancelled: { badge: "secondary", label: "已取消", order: 8, icon: CircleSlash2 },
};

export const TERMINAL_SKILL_RUN_STATUSES: ReadonlySet<RunStatus> = new Set([
  "success",
  "partial_failed",
  "failed",
  "blocked",
  "cancelled",
]);

export const CANCELLABLE_SKILL_RUN_STATUSES: ReadonlySet<RunStatus> = new Set([
  "enqueueing",
  "queued",
  "running",
  "cancel_requested",
]);

export type SkillRunEventStatusMeta = {
  badge: "secondary" | "info" | "success" | "danger" | "warning";
  label: string;
};

const SKILL_RUN_EVENT_STATUS_META: Record<string, SkillRunEventStatusMeta> = {
  enqueueing: { badge: "secondary", label: "排队中" },
  queued: { badge: "secondary", label: "排队中" },
  running: { badge: "info", label: "运行中" },
  progress: { badge: "info", label: "进行中" },
  start: { badge: "info", label: "开始" },
  success: { badge: "success", label: "成功" },
  done: { badge: "success", label: "完成" },
  failed: { badge: "danger", label: "失败" },
  error: { badge: "danger", label: "失败" },
  blocked: { badge: "warning", label: "阻断" },
  skipped: { badge: "secondary", label: "已跳过" },
  cancelled: { badge: "warning", label: "已取消" },
  cancel_requested: { badge: "warning", label: "取消中" },
};

export const SKILL_RUN_STATUS_OPTIONS = (Object.entries(SKILL_RUN_STATUS_META) as Array<
  [RunStatus, SkillRunStatusMeta]
>).map(([value, meta]) => ({
  value,
  label: meta.label,
}));

export function getSkillRunStatusMeta(status: string | null | undefined): SkillRunStatusMeta {
  const key = String(status || "").trim() as RunStatus;
  if (SKILL_RUN_STATUS_META[key]) {
    return SKILL_RUN_STATUS_META[key];
  }
  const fallback = getStatusLabelMeta(key);
  return {
    badge: fallback.badge,
    label: fallback.label || DEFAULT_STATUS_META.label,
    order: DEFAULT_STATUS_META.order,
    icon: DEFAULT_STATUS_META.icon,
  };
}

export function isKnownSkillRunStatus(status: string | null | undefined): status is RunStatus {
  return Object.prototype.hasOwnProperty.call(SKILL_RUN_STATUS_META, String(status || "").trim());
}

export function getReviewDetailStatusMeta(status: string | null | undefined): {
  color: ReviewDetailStatusColor;
  label: string;
  order: number;
} {
  const meta = getSkillRunStatusMeta(status);
  const colorByBadge: Record<SkillRunStatusMeta["badge"], ReviewDetailStatusColor> = {
    secondary: "default",
    info: "processing",
    success: "success",
    danger: "error",
    warning: "warning",
  };
  return {
    color: colorByBadge[meta.badge],
    label: meta.label,
    order: meta.order,
  };
}

export function getSkillRunEventStatusMeta(status: string | null | undefined): SkillRunEventStatusMeta {
  const key = String(status || "").trim().toLowerCase();
  if (SKILL_RUN_EVENT_STATUS_META[key]) {
    return SKILL_RUN_EVENT_STATUS_META[key];
  }
  const fallback = getStatusLabelMeta(key);
  return {
    badge: fallback.badge,
    label: fallback.label,
  };
}

export function isTerminalSkillRunStatus(status: string | null | undefined): boolean {
  return TERMINAL_SKILL_RUN_STATUSES.has(String(status || "").trim() as RunStatus);
}

export function isCancellableSkillRunStatus(status: string | null | undefined): boolean {
  return CANCELLABLE_SKILL_RUN_STATUSES.has(String(status || "").trim() as RunStatus);
}

export function getCancelSkillRunToastMessage(status: string | null | undefined): string {
  return String(status || "").trim() === "cancelled" ? "运行已取消" : "已提交取消请求";
}

type BadgeVariant = "secondary" | "info" | "success" | "danger" | "warning";

export type StatusLabelMeta = {
  label: string;
  badge: BadgeVariant;
};

const STATUS_LABELS: Record<string, StatusLabelMeta> = {
  enqueueing: { label: "排队中", badge: "secondary" },
  queued: { label: "排队中", badge: "secondary" },
  running: { label: "运行中", badge: "info" },
  progress: { label: "进行中", badge: "info" },
  start: { label: "开始", badge: "info" },
  executing: { label: "本次执行中", badge: "info" },
  cancel_requested: { label: "取消中", badge: "warning" },
  success: { label: "成功", badge: "success" },
  succeeded: { label: "成功", badge: "success" },
  done: { label: "完成", badge: "success" },
  ok: { label: "全部符合", badge: "success" },
  completed: { label: "已完成", badge: "success" },
  partial_failed: { label: "部分失败", badge: "warning" },
  blocked: { label: "阻断", badge: "warning" },
  failed: { label: "失败", badge: "danger" },
  error: { label: "出错", badge: "danger" },
  cancelled: { label: "已取消", badge: "secondary" },
  skipped: { label: "已跳过", badge: "secondary" },
  active: { label: "已启用", badge: "success" },
  paused: { label: "已暂停", badge: "secondary" },
  published: { label: "已发布", badge: "success" },
  draft: { label: "草稿", badge: "warning" },
  archived: { label: "已归档", badge: "secondary" },
  enabled: { label: "已启用", badge: "success" },
  disabled: { label: "已停用", badge: "secondary" },
};

export function getStatusLabelMeta(status: string | null | undefined): StatusLabelMeta {
  const key = String(status || "").trim();
  return STATUS_LABELS[key] ?? {
    label: "未知状态",
    badge: "secondary",
  };
}

export function getStatusLabel(status: string | null | undefined): string {
  return getStatusLabelMeta(status).label;
}

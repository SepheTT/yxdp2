export function getWorkflowRunStatusVariant(status?: string | null): "success" | "danger" | "info" | "secondary" {
  switch (status) {
    case "success":
      return "success";
    case "failed":
    case "error":
      return "danger";
    case "running":
    case "queued":
      return "info";
    default:
      return "secondary";
  }
}

export function getWorkflowRunStatusLabel(status?: string | null): string {
  switch (status) {
    case "success":
      return "成功";
    case "failed":
    case "error":
      return "失败";
    case "running":
      return "执行中";
    case "queued":
      return "排队中";
    default:
      return status || "未知";
  }
}

export function formatWorkflowRunDuration(durationMs?: number | null): string | null {
  if (durationMs == null) {
    return null;
  }
  if (durationMs < 1000) {
    return `${durationMs}ms`;
  }
  return `${(durationMs / 1000).toFixed(1)}s`;
}

export function formatWorkflowRunTimestamp(value?: string | null): string {
  if (!value) {
    return "时间未知";
  }
  const parsed = new Date(value);
  if (Number.isNaN(parsed.getTime())) {
    return value;
  }
  return parsed.toLocaleString("zh-CN", {
    month: "numeric",
    day: "numeric",
    hour: "2-digit",
    minute: "2-digit",
  });
}

export function clipWorkflowRuntimeText(value?: string | null, limit = 220): string {
  const text = (value || "").trim();
  if (!text) {
    return "";
  }
  if (text.length <= limit) {
    return text;
  }
  return `${text.slice(0, limit)}...`;
}

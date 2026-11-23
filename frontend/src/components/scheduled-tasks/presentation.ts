import { shanghaiDateTime } from "./one-shot";
import type { ScheduledTask } from "@/lib/api";

const errors: Record<string, { badge: string; alert: string }> = {
  skill_missing: { badge: "能力不可用", alert: "这个能力已不存在或未发布，请另选一个能力。" },
  skill_archived: { badge: "能力已下线", alert: "这个能力已下线，请另选一个能力。" },
  skill_drift_repair_required: { badge: "能力暂不可用", alert: "这个能力暂时不可用，请联系平台管理员。" },
  version_unavailable: { badge: "版本不可用", alert: "这个能力或版本目前不可用，请另选一个能力。" },
  runtime_not_ready: { badge: "能力未就绪", alert: "这个能力尚未准备好，请稍后再试或联系平台管理员。" },
  scheduled_input_unsupported: { badge: "需要选择材料", alert: "这个能力需要在运行时填写专用表单或选择材料，请到能力页面运行。" },
  scheduled_input_required: { badge: "缺少执行内容", alert: "请填写每次执行的内容。" },
  scheduled_input_invalid: { badge: "执行内容有误", alert: "请填写一段普通文字，或按能力要求补齐文字内容。" },
  scheduled_workflow_disabled: { badge: "流程暂不可用", alert: "流程运行暂时关闭，请稍后再试或另选能力。" },
};

export function scheduleConfigError(reason: string) {
  return errors[reason] ?? { badge: "配置异常", alert: "任务配置暂时不可用，请检查能力和执行内容。" };
}

export function scheduleLabel(task: Pick<ScheduledTask, "trigger_type" | "run_at" | "interval_seconds" | "cron_expression">) {
  if (task.trigger_type === "run_at") return `只执行一次 · ${shanghaiDateTime(task.run_at)}`;
  if (task.trigger_type !== "interval") return task.cron_expression || "—";
  const seconds = task.interval_seconds ?? 0;
  if (seconds <= 0) return "—";
  const parts = [[3600, "小时"], [60, "分钟"], [1, "秒"]] as const;
  return `每 ${parts.flatMap(([size, unit]) => {
    const amount = Math.floor((size === 3600 ? seconds : seconds % (size * 60)) / size);
    return amount ? [`${amount} ${unit}`] : [];
  }).join(" ")}`;
}

export function scheduleTimezone(timezone: string | null | undefined) {
  return timezone === "Asia/Shanghai" ? "北京时间" : timezone || "UTC";
}

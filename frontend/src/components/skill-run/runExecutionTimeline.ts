import type { SkillRunEvent } from "@/lib/api";

export type ExecutionTimelineCategory =
  | "llm"
  | "tool"
  | "workflow"
  | "artifact"
  | "validation"
  | "system"
  | "unknown";

export type ExecutionTimelineItem = {
  id: string;
  seq: number;
  status: string;
  title: string;
  subtitle?: string;
  category: ExecutionTimelineCategory;
  time?: string | null;
  eventType: string;
  rawEventForDebug: SkillRunEvent;
};

const TERMINAL_STATUSES = new Set(["done", "success", "succeeded", "failed", "error", "cancelled", "blocked"]);
const ACTIVE_STATUSES = new Set(["running", "progress", "start", "queued", "enqueueing"]);
const SUCCESS_RUN_STATUSES = new Set(["success", "succeeded", "done", "completed"]);

function text(value: unknown): string {
  return typeof value === "string" ? value.trim() : "";
}

function numberValue(value: unknown): number | null {
  return typeof value === "number" && Number.isFinite(value) ? value : null;
}

function payloadRecord(event: SkillRunEvent): Record<string, unknown> {
  const payload = event.payload;
  return payload && typeof payload === "object" && !Array.isArray(payload) ? payload : {};
}

function nestedRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
}

function commandFromPayload(payload: Record<string, unknown>): string {
  const args = nestedRecord(payload.args);
  return text(args.command);
}

function argFromPayload(payload: Record<string, unknown>, key: string): string {
  const args = nestedRecord(payload.args);
  return text(args[key]);
}

function filenameOnly(value: string): string {
  const parts = value.split(/[\\/]/).filter(Boolean);
  return parts[parts.length - 1] || value;
}

function commandArgument(command: string, flag: string): string {
  const escaped = flag.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  const match = command.match(new RegExp(`${escaped}\\s+(?:"([^"]+)"|'([^']+)'|(\\S+))`));
  return match ? String(match[1] || match[2] || match[3] || "").trim() : "";
}

function formatBytes(value: number | null): string {
  if (value == null || value < 0) return "";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${Math.round(value / 1024)} KB`;
  return `${Math.round(value / 1024 / 1024)} MB`;
}

function scriptLabelFromCommand(command: string): string {
  if (!command) return "";
  if (command.includes("parse_ppi_prescriptions.py")) return "解析 PPI 处方表";
  if (command.includes("ppi_review_tools.py")) {
    if (command.includes("normalize-prescription")) return "规范化处方";
    if (command.includes("query-indication")) return "查询适应证依据";
    if (command.includes("query-ddi")) return "查询相互作用";
    if (command.includes("query-dose-regimen")) return "查询用法用量依据";
    if (command.includes("query-administration")) return "查询给药约束";
    if (command.includes("search-kb")) return "检索知识库线索";
    if (command.includes("resolve-lead")) return "解析证据线索";
    if (command.includes("get-evidence")) return "读取证据原文";
    return "执行 PPI 点评工具";
  }
  if (command.includes("validate_result.py")) return "校验输出结果";
  if (command.includes("match_rules.py")) return "匹配规则";
  if (command.includes("evaluate_deterministic.py")) return "执行确定性评估";
  if (command.includes("collect_evidence.py")) return "收集证据";
  if (command.includes("assemble_report.py")) return "生成报告";
  if (command.includes("wc -c") && command.includes("tail -c")) return "检查结果文件摘要";
  return "";
}

function scriptSubtitleFromCommand(command: string): string | undefined {
  if (!command) return undefined;
  if (command.includes("parse_ppi_prescriptions.py")) {
    const input = filenameOnly(commandArgument(command, "--input"));
    const output = filenameOnly(commandArgument(command, "--output"));
    if (input && output) return `${input} → ${output}`;
    if (input) return input;
    if (output) return output;
  }
  if (command.includes("wc -c") && command.includes("tail -c")) {
    const resultMatch = command.match(/(?:wc -c|tail -c \d+)\s+(\S+)/);
    const resultPath = resultMatch ? filenameOnly(resultMatch[1]) : "";
    return resultPath || "结果文件";
  }
  return undefined;
}

function toolLabel(event: SkillRunEvent, payload: Record<string, unknown>): string {
  const commandLabel = scriptLabelFromCommand(commandFromPayload(payload));
  if (commandLabel) return commandLabel;
  const payloadTool = text(payload.tool);
  if (payloadTool === "execute_command") return "执行脚本";
  if (payloadTool === "read_file") return "读取文件";
  if (payloadTool === "write_file") return "写入结果文件";
  if (payloadTool === "list_files") return "列出文件";
  if (payloadTool) return `调用工具：${payloadTool}`;
  const label = text(event.label);
  return label || "正在调用工具";
}

function filePurposeLabel(path: string): string {
  const normalized = path.replace(/\\/g, "/");
  if (normalized === "/input" || normalized.startsWith("/input/")) return "输入文件";
  if (normalized === "/output" || normalized.startsWith("/output/")) return "结果文件";
  if (normalized === "/skill" || normalized.startsWith("/skill/")) return "Skill 文件";
  return "文件";
}

function toolSubtitle(payload: Record<string, unknown>): string | undefined {
  const payloadTool = text(payload.tool);
  const command = commandFromPayload(payload);
  const commandSubtitle = scriptSubtitleFromCommand(command);
  if (commandSubtitle) return commandSubtitle;

  const path = argFromPayload(payload, "path");
  if (!path) return undefined;
  const fileName = filenameOnly(path);
  if (payloadTool === "list_files") {
    return `${filePurposeLabel(path)}目录`;
  }
  if (payloadTool === "read_file") {
    const offset = numberValue(nestedRecord(payload.args).offset);
    const maxChars = numberValue(nestedRecord(payload.args).max_chars);
    const chunks = [fileName || filePurposeLabel(path)];
    if (offset && offset > 0) chunks.push(`从第 ${offset} 字符继续读取`);
    if (maxChars) chunks.push(`最多 ${maxChars} 字符`);
    return chunks.join(" · ");
  }
  if (payloadTool === "write_file") {
    return fileName || filePurposeLabel(path);
  }
  return undefined;
}

function caseStepLabel(event: SkillRunEvent, payload: Record<string, unknown>): string {
  return (
    text(event.label)
    || text(payload.label)
    || text(payload.node)
    || text(payload.step)
    || "执行临床流程"
  );
}

function artifactSubtitle(payload: Record<string, unknown>): string | undefined {
  const rawName = text(payload.name);
  const name = rawName ? filenameOnly(rawName) : "";
  const size = formatBytes(numberValue(payload.size_bytes));
  if (name && size) return `${name} · ${size}`;
  if (name) return name;
  if (size) return size;
  return undefined;
}

function legacyTitle(eventType: string): string {
  switch (eventType) {
    case "plan":
      return "正在制定执行计划";
    case "execute":
      return "正在执行步骤";
    case "execute_done":
      return "步骤执行完成";
    case "final_answer":
      return "正在生成最终结果";
    case "sandbox_ready":
      return "运行环境已就绪";
    case "llm_wait":
      return "等待模型响应";
    default:
      return "";
  }
}

function statusKey(value: string | null | undefined): string {
  return String(value || "").trim().toLowerCase();
}

function isTerminalEvent(item: ExecutionTimelineItem): boolean {
  return TERMINAL_STATUSES.has(statusKey(item.status)) || ["completed", "complete", "skill_succeeded"].includes(item.eventType);
}

function isActiveEvent(item: ExecutionTimelineItem): boolean {
  return ACTIVE_STATUSES.has(statusKey(item.status));
}

function isSuccessfulRunStatus(value: string | null | undefined): boolean {
  return SUCCESS_RUN_STATUSES.has(statusKey(value));
}

function isSuccessfulEvent(item: ExecutionTimelineItem): boolean {
  const status = statusKey(item.status);
  return item.eventType === "completed"
    || item.eventType === "complete"
    || item.eventType === "skill_succeeded"
    || item.eventType === "done"
    || status === "success"
    || status === "succeeded"
    || status === "done";
}

function latestBySeq(items: ExecutionTimelineItem[]): ExecutionTimelineItem | null {
  return [...items].sort((left, right) => right.seq - left.seq)[0] ?? null;
}

function priority(item: ExecutionTimelineItem): number {
  const status = statusKey(item.status);
  if (["failed", "error", "cancelled", "blocked"].includes(status)) return 800;
  if (item.eventType === "completed") return 700;
  if (item.eventType === "tool_call_started") return 600;
  if (item.eventType === "llm_round_started") return 550;
  if (["start"].includes(item.eventType) && isActiveEvent(item)) return 520;
  if (["plan", "execute", "tool_call"].includes(item.eventType) && isActiveEvent(item)) return 500;
  if (!isTerminalEvent(item)) return 300;
  return 100;
}

function borrowStartedToolDetails(items: ExecutionTimelineItem[]): ExecutionTimelineItem[] {
  return items.map((item, index) => {
    if (!["tool_call_finished", "tool_call_failed"].includes(item.eventType)) return item;
    const currentTool = text(payloadRecord(item.rawEventForDebug).tool);
    const previousStarted = [...items.slice(0, index)]
      .reverse()
      .find((candidate) => {
        if (candidate.eventType !== "tool_call_started") return false;
        const candidateTool = text(payloadRecord(candidate.rawEventForDebug).tool);
        return currentTool ? candidateTool === currentTool : true;
      });
    if (!previousStarted) return item;
    const suffix = item.eventType === "tool_call_failed" ? "失败" : "完成";
    return {
      ...item,
      title: `${previousStarted.title}${suffix}`,
      subtitle: item.subtitle || previousStarted.subtitle,
    };
  });
}

function enrichLlmRoundNextActions(items: ExecutionTimelineItem[]): ExecutionTimelineItem[] {
  return items.map((item, index) => {
    if (item.eventType !== "llm_round_started") return item;
    const nextAction = items
      .slice(index + 1)
      .find((candidate) => (
        candidate.category !== "llm"
        && !["started", "queued"].includes(candidate.eventType)
        && candidate.title !== "执行事件"
      ));
    if (!nextAction) return item;
    return {
      ...item,
      subtitle: item.subtitle ? `${item.subtitle} · 下一步：${nextAction.title}` : `下一步：${nextAction.title}`,
    };
  });
}

function completedDisplayScore(item: ExecutionTimelineItem): number {
  const payload = payloadRecord(item.rawEventForDebug);
  let score = 0;
  if (text(payload.display_title)) score += 4;
  if (text(payload.display_summary)) score += 3;
  if (item.subtitle) score += 2;
  if (item.title && item.title !== "运行完成") score += 1;
  return score;
}

function mergeCompletedDisplayItems(
  previous: ExecutionTimelineItem,
  current: ExecutionTimelineItem,
): ExecutionTimelineItem {
  const richer = completedDisplayScore(previous) >= completedDisplayScore(current) ? previous : current;
  const latest = previous.seq >= current.seq ? previous : current;
  return {
    ...richer,
    id: latest.id,
    seq: latest.seq,
    status: latest.status || richer.status,
    time: latest.time ?? richer.time,
  };
}

function foldAdjacentCompletedItems(items: ExecutionTimelineItem[]): ExecutionTimelineItem[] {
  const folded: ExecutionTimelineItem[] = [];
  for (const item of items) {
    const previous = folded[folded.length - 1];
    if (previous?.eventType === "completed" && item.eventType === "completed") {
      folded[folded.length - 1] = mergeCompletedDisplayItems(previous, item);
      continue;
    }
    folded.push(item);
  }
  return folded;
}

export function mapSkillRunEventToTimelineItem(event: SkillRunEvent): ExecutionTimelineItem {
  const eventType = text(event.event_type) || "unknown";
  const payload = payloadRecord(event);
  let title = "执行事件";
  let subtitle: string | undefined;
  let category: ExecutionTimelineCategory = "unknown";

  if (eventType === "llm_round_started") {
    category = "llm";
    title = "正在规划下一步";
    const round = numberValue(payload.round);
    subtitle = round ? `第 ${round} 轮` : undefined;
  } else if (eventType === "tool_call_started") {
    category = "tool";
    title = toolLabel(event, payload);
    subtitle = toolSubtitle(payload);
  } else if (eventType === "tool_call_finished") {
    category = "tool";
    title = `${toolLabel(event, payload)}完成`;
    subtitle = toolSubtitle(payload);
  } else if (eventType === "tool_call_failed") {
    category = "tool";
    title = `${toolLabel(event, payload)}失败`;
    subtitle = toolSubtitle(payload);
  } else if (eventType === "artifact_collected") {
    category = "artifact";
    title = "已生成结果文件";
    subtitle = artifactSubtitle(payload);
  } else if (eventType === "agent_task_created" || eventType === "agent_task_updated") {
    category = "system";
    title = eventType === "agent_task_created" ? "任务已创建" : "任务已更新";
  } else if (eventType === "required_coverage_failed") {
    category = "validation";
    title = "必查覆盖观察失败";
  } else if (eventType === "completed" || eventType === "complete") {
    category = "system";
    title = "运行完成";
  } else if (eventType === "skill_succeeded") {
    category = "system";
    title = text(event.label) || "技能运行完成";
  } else if (["start", "done", "error", "skip"].includes(eventType)) {
    category = "workflow";
    title = caseStepLabel(event, payload);
  } else {
    const legacy = legacyTitle(eventType);
    if (legacy) {
      category = eventType === "llm_wait" ? "llm" : "system";
      title = legacy;
    } else if (eventType === "tool_call") {
      category = "tool";
      title = "正在调用工具";
    }
  }

  const displayTitle = text(payload.display_title);
  const displaySummary = text(payload.display_summary);
  if (displayTitle) title = displayTitle;
  if (displaySummary && eventType !== "artifact_collected") {
    subtitle = displaySummary;
  } else if (displaySummary && !subtitle) {
    subtitle = displaySummary;
  }

  return {
    id: event.event_id || `${event.run_id || "run"}::${event.seq}`,
    seq: Number(event.seq || 0),
    status: event.status || "progress",
    title,
    subtitle,
    category,
    time: event.created_at ?? null,
    eventType,
    rawEventForDebug: event,
  };
}

export function mapSkillRunEventsToTimeline(events: SkillRunEvent[]): ExecutionTimelineItem[] {
  const sorted = events
    .map(mapSkillRunEventToTimelineItem)
    .sort((left, right) => left.seq - right.seq);
  return enrichLlmRoundNextActions(borrowStartedToolDetails(foldAdjacentCompletedItems(sorted)));
}

export function pickCurrentTimelineItem(
  items: ExecutionTimelineItem[],
  runStatus?: string | null,
): ExecutionTimelineItem | null {
  if (items.length === 0) return null;
  if (isSuccessfulRunStatus(runStatus)) {
    const completed = latestBySeq(items.filter((item) => item.eventType === "completed"));
    if (completed) return completed;
    const successful = latestBySeq(items.filter(isSuccessfulEvent));
    if (successful) return successful;
  }
  return [...items].sort((left, right) => {
    const byPriority = priority(right) - priority(left);
    if (byPriority !== 0) return byPriority;
    return right.seq - left.seq;
  })[0] ?? null;
}

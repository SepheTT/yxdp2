/**
 * Publish readiness projection.
 *
 * The verdict is never computed here. The backend runs the real compiler and
 * the real publish gate and returns `{definition_valid, tested, publishable,
 * blocking[]}`; this module turns that into a checklist a normal user can act
 * on, and adds only the two facts the browser genuinely owns: whether the
 * canvas has unsaved edits and whether an unapplied conversation suggestion is
 * pending.
 */

import type { WorkflowV2PublishReadiness } from "@/lib/api";

import { EXTERNAL_WRITE_COPY, workflowV2ReasonMessage, workflowV2RecoveryAction, RECOVERY_ACTION_LABELS } from "./workflow-v2-copy";
import type { RecoveryAction } from "./workflow-v2-copy";

export type ChecklistState = "ok" | "blocked" | "unknown";

export type PublishChecklistItem = {
  key: string;
  label: string;
  detail: string;
  state: ChecklistState;
  recovery: RecoveryAction;
  recoveryLabel: string;
};

export type PublishGateInput = {
  readiness: WorkflowV2PublishReadiness | null;
  /** Canvas edits that have not reached the server yet. */
  hasUnsavedChanges: boolean;
  /** An AI suggestion is waiting for Apply / Discard. */
  hasPendingSuggestion: boolean;
  /** "sample" when the last full-flow test only rehearsed external writes. */
  externalWriteTestMode: "sample" | "real" | null;
};

export type PublishGate = {
  canPublish: boolean;
  items: PublishChecklistItem[];
  /** Non-empty when publishing is disabled; first entry is the headline. */
  blockingMessages: string[];
};

function item(
  key: string,
  label: string,
  detail: string,
  state: ChecklistState,
  recovery: RecoveryAction = "none",
): PublishChecklistItem {
  return { key, label, detail, state, recovery, recoveryLabel: RECOVERY_ACTION_LABELS[recovery] };
}

export function buildPublishGate(input: PublishGateInput): PublishGate {
  const { readiness } = input;
  const items: PublishChecklistItem[] = [];
  const blockingMessages: string[] = [];

  if (input.hasPendingSuggestion) {
    items.push(item("suggestion", "对话建议", "还有一轮修改建议没有应用或放弃", "blocked", "edit"));
    blockingMessages.push("还有一轮修改建议没有应用或放弃，请先处理。");
  }
  if (input.hasUnsavedChanges) {
    items.push(item("unsaved", "画布修改", "还有没有保存的画布修改", "blocked", "edit"));
    blockingMessages.push("还有没有保存的画布修改，请等待自动保存完成。");
  }

  if (!readiness) {
    items.push(item("readiness", "发布检查", "正在确认当前草稿是否满足发布条件", "unknown"));
    return { canPublish: false, items, blockingMessages: blockingMessages.length ? blockingMessages : ["正在确认发布条件…"] };
  }

  items.push(item(
    "definition",
    "流程结构与配置",
    readiness.definition_valid ? "配置检查通过" : "配置检查未通过，请回到编辑修正",
    readiness.definition_valid ? "ok" : "blocked",
    readiness.definition_valid ? "none" : "edit",
  ));
  items.push(item(
    "tested",
    "整个流程测试",
    readiness.tested ? "当前草稿已完整测试通过" : "当前草稿还没有完整测试通过",
    readiness.tested ? "ok" : "blocked",
    readiness.tested ? "none" : "retest",
  ));

  const dependencies = readiness.dependencies ?? {};
  if ((dependencies.knowledge_document_count ?? 0) > 0) {
    items.push(item("knowledge", "知识库", `${dependencies.knowledge_document_count} 个可用`, "ok"));
  }
  if ((dependencies.external_operation_count ?? 0) > 0) {
    items.push(item(
      "external",
      "外部系统连接",
      `${dependencies.external_connection_count ?? 0} 个可用`,
      "ok",
    ));
  }
  if ((dependencies.capability_count ?? 0) > 0) {
    items.push(item(
      "capabilities",
      "调用能力",
      `${dependencies.capability_count} 个${dependencies.capability_versions_locked ? "（版本已锁定）" : ""}`,
      "ok",
    ));
  }

  for (const blocking of readiness.blocking ?? []) {
    const message = workflowV2ReasonMessage(blocking.code);
    const recovery = workflowV2RecoveryAction(blocking.code);
    items.push(item(`blocking:${blocking.code}`, "需要处理", message, "blocked", recovery));
    blockingMessages.push(message);
  }

  if (readiness.is_published) {
    blockingMessages.push("这个版本已经发布过了，继续修改会创建新的未发布草稿。");
  }

  const canPublish = Boolean(
    readiness.publishable && !input.hasUnsavedChanges && !input.hasPendingSuggestion,
  );
  return { canPublish, items, blockingMessages };
}

/**
 * Publish-time disclosure for external writes.
 *
 * A sample-only test is publishable, but the freeze requires the publish view
 * to say so in as many words rather than implying a real write happened.
 */
export function externalWriteDisclosure(
  mode: "sample" | "real" | null,
  hasExternalWrites: boolean,
): string | null {
  if (!hasExternalWrites) return null;
  if (mode === "real") return "外部写入已真实发送并成功。";
  if (mode === "sample") return EXTERNAL_WRITE_COPY.sampleOnlyPublishNote;
  return null;
}

// -- run handoff --------------------------------------------------------------

export type RunEntryKey = "run_now" | "use_in_chat" | "schedule" | "developer_api" | "capability_centre";

/** Navigation to the frozen child batch launcher; host revalidates eligibility. */
export function fixedBatchRunHref(value: unknown): string | null {
  const definition = value as { format?: string; nodes?: Array<{ id: string; type: string; config?: { fields?: Array<{ type: string }> } }>;
    frozen_dependencies?: { skills?: { check_record?: { skill_id?: string; skill_version_id?: string } } } } | null;
  if (definition?.format !== "general_workflow_v2"
    || !definition.nodes?.some((node) => node.id === "start" && node.type === "start_input"
      && node.config?.fields?.some((field) => field.type === "list<encounter>"))
    || !definition.nodes.some((node) => node.id === "check_records" && node.type === "iteration")) return null;
  const child = definition.frozen_dependencies?.skills?.check_record;
  return child?.skill_id && child.skill_version_id
    ? `/skills/${encodeURIComponent(child.skill_id)}/run?skill_version_id=${encodeURIComponent(child.skill_version_id)}&batch=1`
    : null;
}

export type RunEntry = {
  key: RunEntryKey;
  label: string;
  description: string;
  href: string;
  primary?: boolean;
};

/**
 * The five entries the publish success page must offer.
 *
 * Every href except 返回能力中心 carries the exact published version, and each
 * target really reads it: the run form asks the host for that version's config
 * and submits `skill_version_id`; the chat handoff pre-selects the capability
 * and sends `requested_skill_version_id` on the first turn; the scheduled-task
 * dialog stores the pin on the task the scheduler later runs; the developer
 * page reads that version's own interface readiness. The freeze's 立即运行 is
 * the manual run form, so it never resolves to a chat or case shell here.
 */
export function publishedRunEntries(input: {
  skillId: string;
  versionId: string;
}): RunEntry[] {
  const version = encodeURIComponent(input.versionId);
  const skill = encodeURIComponent(input.skillId);
  return [
    {
      key: "run_now",
      label: "立即运行",
      description: "打开这个已发布版本的运行表单",
      href: `/skills/${skill}/run?skill_version_id=${version}`,
      primary: true,
    },
    {
      key: "use_in_chat",
      label: "在对话中使用",
      description: "在对话中选择并使用此能力",
      href: `/chat?skill_id=${skill}&skill_version_id=${version}`,
    },
    {
      key: "schedule",
      label: "创建定时任务",
      description: "按计划自动执行",
      href: `/scheduled-tasks?skill_id=${skill}&skill_version_id=${version}`,
    },
    {
      key: "developer_api",
      label: "通过接口调用（开发者）",
      description: "查看当前版本的接入说明",
      href: `/external-apis?skill_id=${skill}&skill_version_id=${version}`,
    },
    {
      key: "capability_centre",
      label: "返回能力中心",
      description: "回到能力目录",
      href: "/my-skills",
    },
  ];
}

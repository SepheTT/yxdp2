/**
 * View model for 信息中心 › 外部系统连接.
 *
 * Every status here is a projection of a persisted backend fact
 * (`status`, `config_revision`, `last_checked_revision`, `last_check_status`).
 * The page never infers "已连接" from a successful save, and never keeps a
 * browser-only "checked" bit.
 */

import type { ExternalConnection, ExternalOperation } from "@/lib/api";

export type ConnectionReadiness = "connected" | "needs_recheck" | "needs_attention" | "disabled";

export const CONNECTION_READINESS_LABELS: Record<ConnectionReadiness, string> = {
  connected: "已连接",
  needs_recheck: "需要重新检查",
  needs_attention: "需要处理",
  disabled: "已停用",
};

/**
 * Frozen state table (connection UI freeze §7).
 *
 * Order matters: a disabled connection reads as 已停用 even if its last check
 * succeeded, and a changed address/secret reads as 需要重新检查 even if the
 * previous check succeeded — that is exactly what the revision pair encodes.
 */
export function connectionReadiness(
  connection: Pick<
    ExternalConnection,
    "status" | "config_revision" | "last_checked_revision" | "last_check_status"
  >,
): ConnectionReadiness {
  if (connection.status !== "active") return "disabled";
  if ((connection.config_revision ?? 0) !== (connection.last_checked_revision ?? 0)) return "needs_recheck";
  if (connection.last_check_status === "success") return "connected";
  return "needs_attention";
}

export function connectionReadinessLabel(connection: Parameters<typeof connectionReadiness>[0]): string {
  return CONNECTION_READINESS_LABELS[connectionReadiness(connection)];
}

/**
 * Neutral usage copy. The freeze forbids "2 个流程使用": one number covers both
 * capabilities and flows, and the administrator must not read it as "flows only".
 */
export function connectionUsageLabel(count: number | null | undefined): string {
  return `${Math.max(0, Number(count ?? 0))} 项在用`;
}

export function operationStatusLabel(status: ExternalOperation["status"]): string {
  return status === "active" ? "已启用" : "已停用";
}

export function operationEffectLabel(effect: ExternalOperation["effect"]): string {
  return effect === "write" ? "写入数据" : "读取数据";
}

export const FIELD_LOCATION_LABELS: Record<string, string> = {
  path: "接口路径",
  query: "查询条件",
  body: "请求内容",
};

export const FIELD_TYPE_LABELS: Record<string, string> = {
  text: "文本",
  number: "数字",
  boolean: "是否",
  object: "结构",
  list: "列表",
};

/** Methods the backend accepts, split by effect. Not a free-form field. */
export const READ_METHODS = ["GET", "POST"] as const;
export const WRITE_METHODS = ["POST", "PUT", "PATCH"] as const;

export function allowedMethods(effect: ExternalOperation["effect"]): readonly string[] {
  return effect === "write" ? WRITE_METHODS : READ_METHODS;
}

export const AUTH_TYPE_LABELS: Record<string, string> = {
  none: "无需认证",
  bearer_token: "访问令牌",
  api_key_header: "请求头密钥",
  basic: "用户名密码",
};

/**
 * Stable backend code → recovery copy.
 *
 * A raw code must never reach the screen; an unmapped code falls back to a
 * generic sentence rather than being printed.
 */
const ERROR_MESSAGES: Record<string, string> = {
  connection_not_found: "这个连接已不存在，请刷新列表。",
  connection_exists: "已经有同名连接编号，请换一个。",
  connection_inactive: "连接已停用，启用后才能使用。",
  connection_not_ready: "连接配置有变化，请重新检查连接。",
  operation_not_found: "这个操作已不存在或已停用。",
  operation_exists: "已经有同名操作编号，请换一个。",
  operation_contract_immutable: "这个操作已被发布版本使用，不能改动它的请求或返回字段。请新建一个操作，再让新草稿绑定并测试。",
  operation_referenced_by_published: "这个操作仍被已发布的能力或流程使用，不能删除。可以先停用它。",
  invalid_external_operations: "外部操作绑定格式不正确。",
  encryption_key_missing: "平台还没有配置加密密钥，暂时不能保存密钥。请联系系统管理员。",
  authentication_failed: "认证信息不可用，请重新填写密钥后再检查连接。",
  invalid_base_url: "服务地址格式不正确，请填写完整的 http(s) 地址。",
  invalid_auth_config: "认证配置不完整，请补全后再保存。",
  invalid_operation: "操作配置不完整，请检查请求方式、路径和字段。",
  unreachable: "没有连上目标系统，请确认地址和网络。",
  timeout: "目标系统响应超时。",
  response_too_large: "目标系统返回内容过大。",
};

export function connectionErrorMessage(code: string | null | undefined, fallback?: string): string {
  const key = String(code ?? "").trim();
  return ERROR_MESSAGES[key] ?? fallback ?? "操作没有完成，请稍后再试。";
}

/** A contract an already-published version depends on may not be edited in place. */
export function operationContractLocked(operation: Pick<ExternalOperation, "in_use_count">): boolean {
  return Number(operation.in_use_count ?? 0) > 0;
}

export function operationDeletable(operation: Pick<ExternalOperation, "in_use_count">): boolean {
  return !operationContractLocked(operation);
}

export function lastCheckedLabel(
  isoOrNull: string | null | undefined,
  now: Date = new Date(),
): string {
  const raw = String(isoOrNull ?? "").trim();
  if (!raw) return "尚未检查";
  const checkedAt = new Date(raw.includes("T") || raw.includes(" ") ? raw : `${raw}T00:00:00`);
  if (Number.isNaN(checkedAt.getTime())) return "尚未检查";
  const deltaMs = now.getTime() - checkedAt.getTime();
  if (deltaMs >= 0 && deltaMs < 5 * 60 * 1000) return "刚刚检查";
  const sameDay = checkedAt.toDateString() === now.toDateString();
  const hh = String(checkedAt.getHours()).padStart(2, "0");
  const mm = String(checkedAt.getMinutes()).padStart(2, "0");
  if (sameDay) return `今天 ${hh}:${mm} 检查`;
  const yesterday = new Date(now.getTime() - 24 * 60 * 60 * 1000);
  if (checkedAt.toDateString() === yesterday.toDateString()) return "昨天检查";
  const y = checkedAt.getFullYear();
  const m = String(checkedAt.getMonth() + 1).padStart(2, "0");
  const d = String(checkedAt.getDate()).padStart(2, "0");
  return `${y}-${m}-${d} 检查`;
}

export type OperationDraft = {
  operation_id: string;
  display_name: string;
  status: "active" | "inactive";
  effect: "read" | "write";
  method: string;
  path: string;
  request_fields: Array<{ field_key: string; display_name: string; type: string; required: boolean; location: string }>;
  response_fields: Array<{ field_key: string; display_name: string; type: string; required: boolean; source_path: string[] }>;
  sample_response?: Record<string, unknown> | null;
};

const IDENTIFIER = /^[a-z][a-z0-9_]{0,63}$/;
const FIELD_KEY = /^[A-Za-z_][A-Za-z0-9_]{0,63}$/;

/**
 * Inline feedback only. The backend re-validates everything and remains the
 * single owner of the contract; this exists so an administrator sees the
 * problem next to the field instead of as a save failure.
 */
export function validateOperationDraft(draft: OperationDraft): string[] {
  const issues: string[] = [];
  if (!IDENTIFIER.test(draft.operation_id)) issues.push("操作编号只能使用小写字母、数字和下划线，且以字母开头。");
  if (!draft.display_name.trim()) issues.push("请填写操作名称。");
  if (!allowedMethods(draft.effect).includes(draft.method)) {
    issues.push(
      draft.effect === "write"
        ? "写入数据只能使用 POST、PUT 或 PATCH。"
        : "读取数据只能使用 GET 或 POST。",
    );
  }
  if (!draft.path.startsWith("/")) issues.push("接口路径必须以 / 开头。");

  const placeholders = [...draft.path.matchAll(/\{([^{}]*)\}/g)].map((match) => match[1]);
  const pathFields = new Set(
    draft.request_fields.filter((field) => field.location === "path").map((field) => field.field_key),
  );
  for (const placeholder of placeholders) {
    if (!placeholder || !pathFields.has(placeholder)) {
      issues.push(`接口路径里的 {${placeholder}} 没有对应的“接口路径”发送字段。`);
    }
  }
  for (const key of pathFields) {
    if (!placeholders.includes(key)) issues.push(`发送字段“${key}”标记为接口路径，但路径里没有 {${key}}。`);
  }

  const requestKeys = new Set<string>();
  for (const field of draft.request_fields) {
    if (!FIELD_KEY.test(field.field_key)) issues.push(`发送字段编号“${field.field_key}”格式不正确。`);
    if (requestKeys.has(field.field_key)) issues.push(`发送字段“${field.field_key}”重复。`);
    requestKeys.add(field.field_key);
    if (!field.display_name.trim()) issues.push(`发送字段“${field.field_key}”缺少名称。`);
  }
  const responseKeys = new Set<string>();
  for (const field of draft.response_fields) {
    if (!FIELD_KEY.test(field.field_key)) issues.push(`返回字段编号“${field.field_key}”格式不正确。`);
    if (responseKeys.has(field.field_key)) issues.push(`返回字段“${field.field_key}”重复。`);
    responseKeys.add(field.field_key);
    if (!field.source_path.length) issues.push(`返回字段“${field.field_key}”缺少取值位置。`);
  }
  return [...new Set(issues)];
}

export function searchConnections(connections: ExternalConnection[], query: string): ExternalConnection[] {
  const needle = query.trim().toLowerCase();
  if (!needle) return connections;
  return connections.filter((connection) =>
    connection.display_name.toLowerCase().includes(needle)
    || connection.connection_id.toLowerCase().includes(needle)
    || connection.operations.some((operation) => operation.display_name.toLowerCase().includes(needle)),
  );
}

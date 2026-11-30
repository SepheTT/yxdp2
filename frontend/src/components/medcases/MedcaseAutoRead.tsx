"use client";

import { useCallback, useState } from "react";
import Link from "next/link";
import { Button } from "@/components/ui/button";
import { ApiRequestError } from "@/lib/api";
import {
  queryMedcaseAutoReads,
  retryMedcaseAutoRead,
  type MedcaseAutoRead,
  type MedcaseReadState,
} from "@/lib/hospital-api";
import { useMedImportPolling } from "@/hooks/useMedImportPolling";
import { MEDCASE_READ_STATUS_LABELS } from "./medcase-format";

// 文案统一在 medcase-format，工作台与病案列表用同一套说法。
const LABELS: Record<string, string> = {
  ...MEDCASE_READ_STATUS_LABELS,
  succeeded: "已完成",
};
const REASONS: Record<string, string> = {
  SUBMISSION_UNKNOWN: "导入提交结果未知，请先核对导入任务，避免重复提交。",
  REMOTE_UNAVAILABLE: "暂时无法查询导入服务，后台将继续尝试。",
  REMOTE_CONTRACT_INVALID: "导入服务返回信息不符合要求，请联系管理员核对接口版本。",
  REMOTE_TASK_CONTEXT_MISMATCH: "无法确认导入任务的归属，请人工核对。",
  REMOTE_RESULT_MCID_MISSING: "导入结果缺少病案标识，请联系管理员。",
  AUTO_READ_SOURCE_NOT_READY: "病案数据尚未就绪，后台将继续尝试。",
  AUTO_READ_SOURCE_EMPTY: "病案没有明细，无法读入。",
  AUTO_READ_SOURCE_IDENTITY_MISSING: "病案缺少院区信息，无法读入。",
  AUTO_READ_SOURCE_IDENTITY_UNKNOWN: "历史任务的源病案无法核实，请重新提交读入。",
  AUTO_READ_SOURCE_IMPORT_PENDING: "病案仍在导入，请等导入完成后再读入。",
  AUTO_READ_SOURCE_UNCERTAIN: "后续导入失败或结果不明，源数据可能未同步完整，请核对后重新导入。",
  AUTO_READ_IDENTITY_CONFLICT: "身份信息有变化或与已有就诊重叠，请人工确认。",
  AUTO_READ_MULTIPLE_ENCOUNTERS: "存在多个关联就诊，请人工确认。",
  AUTO_READ_VERSION_VOIDED: "病历已作废，需要人工处理。",
  AUTO_READ_ACCOUNT_CHANGED: "导入账号绑定已变化，请联系管理员核对。",
  AUTO_READ_PROCESSING_FAILED: "病历整理失败，可重试读入。",
  AUTO_READ_PROCESSING_STALLED: "病历整理长时间无进展，可重试读入。",
  AUTO_READ_INTERRUPTED_EXHAUSTED: "后台读入多次中断，可重试读入。",
  AUTO_READ_PROCESSING_DEFERRED: "暂时无法检查病历整理进度，后台将继续尝试。",
  IDENTIFIER_REQUIRED: "缺少身份号码，请补充后确认。",
  HIS_SOURCE_NOT_FOUND: "找不到这份病案，请刷新列表。",
};

export const medcaseReadFailure = (code?: string) =>
  (code && REASONS[code]) || "读入未成功，请稍后重试。";

export function medcaseReadError(error: unknown): string {
  if (error instanceof ApiRequestError && error.error_code && REASONS[error.error_code]) {
    return REASONS[error.error_code];
  }
  return error instanceof Error ? error.message : "读入未成功，请稍后重试";
}

export function useMedcaseAutoReads(kind: "inpatient" | "discharged", ids: string[], active: boolean) {
  const key = JSON.stringify([...new Set(ids)].sort());
  const load = useCallback((signal: AbortSignal) => queryMedcaseAutoReads(kind, JSON.parse(key), signal), [kind, key]);
  const poll = useMedImportPolling(load, active, 5000);
  const items = poll.data?.items ?? [];
  return { ...poll, byTask: new Map(items.filter(item => item.remote_task_id).map(item => [item.remote_task_id!, item])),
    unresolved: items.filter(item => !item.remote_task_id), enabled: poll.data?.enabled };
}

export function MedcaseAutoReadStatus({ job, enabled, refresh, showRetry = true, from = "/med-cases/import" }: {
  job?: MedcaseAutoRead; enabled?: boolean; refresh: () => void; showRetry?: boolean; from?: string;
}) {
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  if (!job) return <span className="text-xs text-muted-foreground">—</span>;
  const paused = enabled === false && !["succeeded", "failed", "needs_manual", "import_failed", "cancelled"].includes(job.status);
  const needsConfirmation = job.status === "needs_manual" || !job.encounter_id;
  const href = job.version_id && (needsConfirmation
    ? `/patient-records/uploads/${encodeURIComponent(job.version_id)}?from=${encodeURIComponent(from)}`
    : `/patient-records/${encodeURIComponent(job.encounter_id!)}?version=${encodeURIComponent(job.version_id)}&from=${encodeURIComponent(from)}`);
  return <div className="space-y-1 text-xs min-w-32">
    <p>{paused ? "自动读入已暂停" : LABELS[job.status] ?? "待处理"}</p>
    {job.error_code ? <p className="text-muted-foreground">{REASONS[job.error_code] ?? "自动读入尚未完成，请核对病案或联系管理员。"}</p> : null}
    {href ? <Link className="text-primary underline" href={href}>{needsConfirmation ? "人工确认" : "查看病历"}</Link> : null}
    {showRetry && job.can_retry && enabled !== false ? <Button size="sm" variant="outline" disabled={busy} onClick={async () => {
      setBusy(true); setError("");
      try { await retryMedcaseAutoRead(job.job_id); refresh(); }
      catch { setError("重试失败，请刷新状态后再试。"); }
      finally { setBusy(false); }
    }}>{busy ? "正在重试…" : "重试读入"}</Button> : null}
    {error ? <p role="alert">{error}</p> : null}
  </div>;
}

export function MedcaseReadStatus({ state }: { state?: MedcaseReadState }) {
  return <div className="space-y-1 text-xs">
    {state?.job ? <MedcaseAutoReadStatus job={{ ...state.job, status: state.status }} from="/med-cases" showRetry={false} refresh={() => undefined} />
      : <span className="text-muted-foreground">{state?.version_id && state.status === "succeeded" ? "已读入" : LABELS[state?.status ?? "unread"] ?? "尚未读入"}</span>}
    {state?.status === "needs_manual" && !state.job?.version_id ? <Link className="block text-primary underline" href="/patient-records?tab=his">前往院内病案确认</Link> : null}
    {state?.using_previous ? <p className="text-muted-foreground">当前使用上次成功读入的版本</p> : null}
    {state?.detail_count === 0 ? <p className="text-muted-foreground">暂无病案明细</p> : null}
  </div>;
}

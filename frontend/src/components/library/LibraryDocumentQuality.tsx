"use client";

import { useEffect, useRef, useState } from "react";
import { markLibraryQualityReviewed, type LibraryDocumentQuality as Quality, type LibraryFile } from "@/lib/api";
import { Button } from "@/components/ui/button";

export const qualityStateLabel = (state: Quality["state"]) => ({
  needs_attention: "待处理质量问题",
  reviewed_with_limits: "已核对，仍有限制",
  clear: "暂无资料维护待办",
  not_applicable: "未做内容识别",
})[state];

export function isLibraryUsageIssue(issue: Quality["issues"][number]): boolean {
  return issue.code !== "identity" && issue.code !== "identity_conflict"
    && !issue.code.startsWith("ocr_quality_candidate_");
}

export function libraryTableUsageNotice(file: LibraryFile): string | undefined {
  const structure = file.document_structure_summary;
  if (structure?.status !== "ready") return;
  const untrusted = structure.untrusted_table_count ?? 0;
  const limited = structure.limited_table_count ?? 0;
  if (untrusted > 0) return `${untrusted} 张表格识别结果尚未核准，用到这些表格时请查看原件。`
    + (limited > 0 ? `另有 ${limited} 张表格只有部分内容可用于问答。` : "");
  if (limited > 0) return `${limited} 张表格只有部分内容可用于问答，使用时请查看原件。`;
}

const actionLabel = {
  identity: "校对身份",
  content: "核对识别内容",
  supplement: "查看正文与补录",
  reprocess: "重新识别",
  upload_clear_copy: "上传清晰件",
};

export function LibraryDocumentQuality({ fileId, summary, useNotice, showMaintenance = true, canWrite, canOpenIdentity = true, canReprocess = true, hiddenActions = [], onAction, onChanged }: {
  fileId: string;
  summary?: Quality | null;
  useNotice?: string;
  showMaintenance?: boolean;
  canWrite: boolean;
  canOpenIdentity?: boolean;
  canReprocess?: boolean;
  hiddenActions?: readonly (keyof typeof actionLabel)[];
  onAction: (action: Quality["issues"][number]["action"]) => void;
  onChanged: () => void;
}) {
  const [current, setCurrent] = useState(summary);
  const [confirming, setConfirming] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const request = useRef(0);
  useEffect(() => {
    request.current += 1;
    setCurrent(summary); setConfirming(false); setError(""); setBusy(false);
    return () => { request.current += 1; };
  }, [fileId, summary?.fingerprint, canWrite]);
  useEffect(() => {
    // A same-version list/detail refresh may have started before our POST.
    // It cannot revoke this component's successfully saved acknowledgement.
    setCurrent(previous => previous?.fingerprint === summary?.fingerprint
      && previous?.state === "reviewed_with_limits" && summary?.state === "needs_attention"
      ? previous : summary);
  }, [fileId, summary?.fingerprint, summary?.state, summary?.reviewed_at]);
  const issues = (current?.issues ?? []).filter(issue =>
    (showMaintenance || isLibraryUsageIssue(issue)) && (!useNotice || issue.code !== "table_structure"));
  if (!useNotice && (!current || current.state === "not_applicable" || (!showMaintenance && issues.length === 0))) return null;

  async function review() {
    if (busy || !canWrite || !current?.can_mark_reviewed) return;
    const token = ++request.current;
    setBusy(true); setError("");
    try {
      const result = await markLibraryQualityReviewed(fileId, current.fingerprint);
      if (request.current !== token) return;
      setCurrent(result); setConfirming(false); onChanged();
    } catch (err) {
      if (request.current !== token) return;
      const status = (err as { status?: number }).status;
      setError(status === 409 ? "资料已变化，请刷新后重新核对。" : "记录核对未完成，请重试。");
    } finally {
      if (request.current === token) setBusy(false);
    }
  }

  return <section data-testid="library-document-quality" className="file-detail-section space-y-3 rounded-lg border border-faint p-3 text-xs">
    <div className="font-medium">
      {useNotice || !showMaintenance ? "使用提示" : current ? `资料质量 · ${qualityStateLabel(current.state)}` : "资料质量"}
    </div>
    {useNotice ? <p className="leading-5 text-warning-fg">{useNotice}</p> : null}
    {issues.map(issue => <div key={issue.code} className="space-y-1.5">
      <div className="font-medium">{issue.title}</div>
      <p className="leading-5 text-muted-foreground">{issue.description}</p>
      {!!issue.pages?.length &&
        <p className="leading-5 text-muted-foreground">第 {issue.pages.join("、")} 页识别内容不可靠。</p>}
      {!hiddenActions.includes(issue.action) && <Button size="sm" variant="outline" disabled={busy || (issue.action === "reprocess" && (!canWrite || !canReprocess)) || (issue.action === "identity" && !canOpenIdentity)}
        onClick={() => onAction(issue.action)}>{actionLabel[issue.action]}</Button>}
      {issue.action === "identity" && !canOpenIdentity && <p className="text-muted-foreground">请联系资料管理员校对身份。</p>}
      {issue.action === "reprocess" && (!canWrite || !canReprocess) && <p className="text-muted-foreground">请联系资料负责人处理。</p>}
    </div>)}
    {showMaintenance && current?.state === "reviewed_with_limits" && <p className="leading-5 text-muted-foreground">
      已记录本版本的核对。以上使用限制仍保留；资料更新后需要重新核对。
    </p>}
    {canWrite && current?.can_mark_reviewed && (!confirming ?
      <Button size="sm" variant="outline" onClick={() => setConfirming(true)}>标记已核对</Button> :
      <div className="space-y-2 rounded-md bg-secondary p-3">
        <p className="leading-5">请先对照原件核对以上问题。此操作只记录核对进度，原有使用限制仍保留。</p>
        <div className="flex gap-2">
          <Button size="sm" disabled={busy} onClick={() => void review()}>{busy ? "正在记录…" : "确认已核对"}</Button>
          <Button size="sm" variant="ghost" disabled={busy} onClick={() => setConfirming(false)}>取消</Button>
        </div>
      </div>)}
    {error && <p role="alert" className="text-danger-fg">{error}</p>}
  </section>;
}

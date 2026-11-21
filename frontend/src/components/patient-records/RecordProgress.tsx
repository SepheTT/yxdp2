"use client";

import { useEffect, useState } from "react";
import { Button } from "@/components/ui/button";
import {
  getPatientRecordProgress, listPatientRecordPages, retryPatientRecordPages, resumePatientRecordFacts, retryPatientRecordSnapshot,
  type PatientRecordPage, type PatientRecordProgress as Progress,
} from "@/lib/api";
import { patientRecordError, patientRecordReadTime, EMPTY_HIS_MESSAGE, PATIENT_RECORD_FACTS_PAUSED_STATUS } from "@/lib/patient-records";
import type { PageFilter } from "@/lib/patient-record-reading";

export function progressText(progress: Progress): string {
  if (progress.source_kind === "mda_medcase" && progress.total_details === 0) return EMPTY_HIS_MESSAGE;
  if (progress.source_kind === "mda_medcase") return `院内病案转录 ${progress.processed_details ?? 0}/${progress.total_details ?? 0} 条明细 · ${progress.operation_status === "failed" ? "转录失败" : progress.recognition_status === "complete" ? "已完成" : "等待处理"}`;
  const lead = progress.recognition_status === "complete" ? "逐页识别已结束" : "正在识别";
  return `${lead} ${progress.processed_pages}/${progress.total_pages} 页：` +
    `成功 ${progress.success_pages} 页 · 失败 ${progress.failed_pages} 页 · 待处理 ${progress.pending_pages} 页`;
}

export function RecordProgress({ versionId, canRetry, onFilter, onPage, onRetry, onUpdate, refreshKey = 0, showEmptySourceMessage = true }: {
  versionId: string; canRetry: boolean; refreshKey?: number;
  showEmptySourceMessage?: boolean;
  onFilter?: (filter: PageFilter) => void;
  onPage?: (page: number) => void;
  onRetry?: () => void;
  onUpdate?: (progress: Progress) => void;
}) {
  const [progress, setProgress] = useState<Progress | null>(null);
  const [error, setError] = useState("");
  const [expanded, setExpanded] = useState(false);
  const [failed, setFailed] = useState<PatientRecordPage[]>([]);
  const [failedError, setFailedError] = useState("");
  const [busyPage, setBusyPage] = useState<number | null>(null);
  const [retryError, setRetryError] = useState("");
  const [refresh, setRefresh] = useState(0);
  const [filterView, setFilterView] = useState<"failed" | "low_confidence" | null>(null);
  const [filteredPages, setFilteredPages] = useState<PatientRecordPage[]>([]);

  useEffect(() => {
    setProgress(null);
    setFailed([]);
    setFilterView(null);
  }, [versionId]);
  useEffect(() => {
    let active = true;
    setError("");
    void getPatientRecordProgress(versionId)
      .then((value) => { if (active) { setProgress(value); onUpdate?.(value); } })
      .catch((reason) => { if (active) setError(patientRecordError(reason)); });
    return () => { active = false; };
  }, [versionId, refresh, refreshKey]);

  useEffect(() => {
    if (!progress || (progress.source_kind === "mda_medcase" && (progress.total_details === 0 || (progress.recognition_status === "complete" && ["complete", "failed"].includes(progress.document_structure?.status ?? "complete") && (!progress.facts || ["published","failed","paused"].includes(progress.facts.status))))) || (progress.recognition_status === "complete" &&
        ["complete", "failed"].includes(progress.document_structure?.status ?? "complete") &&
        (progress.document_structure?.status === "failed" || !progress.facts ||
          ["published", "failed", "paused"].includes(progress.facts.status)) &&
        (!progress.sourceqa_index || ["complete", "failed"].includes(progress.sourceqa_index.status)))) return;
    let active = true;
    const timer = window.setInterval(() => {
      void getPatientRecordProgress(versionId)
        .then((value) => {
          if (active) { setProgress(value); setError(""); onUpdate?.(value); }
        })
        .catch((reason) => { if (active) setError(patientRecordError(reason)); });
    }, 2500);
    return () => { active = false; window.clearInterval(timer); };
  }, [versionId, progress?.recognition_status, progress?.document_structure?.status, progress?.facts?.status, progress?.sourceqa_index?.status]);

  const structure = progress?.document_structure;
  const structureText = structure?.status === "complete" ? "已完成" : structure?.status === "failed"
    ? "整理失败，可继续按页面阅读" : structure?.status === "running"
      ? `进行中${structure.total_windows ? `（${structure.completed_windows}/${structure.total_windows}）` : ""}`
      : structure?.status === "pending" ? "等待开始" : "尚未开始";
  const qaIndex = progress?.sourceqa_index;
  const indexText = qaIndex?.status === "complete" ? "已完成"
    : qaIndex?.status === "failed" ? `失败：${qaIndex.reason || "请联系管理员"}` : "建立中";
  const facts = progress?.facts;
  const quotaPaused = facts?.error_code === "provider_quota_exhausted";
  const factsText = facts?.notice ? facts.notice + (quotaPaused ? " 模型账号额度不足，已暂停，充值后可继续" : "") : quotaPaused ? "模型账号额度不足，已暂停，充值后可继续" : facts?.status === "paused"
    ? PATIENT_RECORD_FACTS_PAUSED_STATUS : facts?.status === "published"
    ? facts.failed ? "部分未能整理" : "已整理"
    : facts?.status === "failed" || (facts?.failed && facts.completed === facts.total)
      ? "整理未完成，原文仍可查阅"
      : facts?.status === "running" || facts?.status === "pending"
        ? `整理中（${facts.completed}/${facts.total}）`
        : "文书目录整理完成后会自动开始";

  useEffect(() => {
    if (!expanded || !progress || progress.source_kind === "mda_medcase") return;
    let active = true;
    void listPatientRecordPages(versionId, "failed", 500)
      .then((result) => {
        if (active) { setFailed(result.items); setFailedError(""); }
      })
      .catch((reason) => { if (active) setFailedError(patientRecordError(reason)); });
    return () => { active = false; };
  }, [expanded, versionId, progress?.failed_pages, refresh]);
  useEffect(() => {
    if (!filterView || onFilter) return;
    let active = true;
    void listPatientRecordPages(versionId, filterView, 500)
      .then((result) => {
        if (active) { setFilteredPages(result.items); setFailedError(""); }
      })
      .catch((reason) => { if (active) setFailedError(patientRecordError(reason)); });
    return () => { active = false; };
  }, [filterView, onFilter, versionId, refresh]);

  function chooseFilter(value: "failed" | "low_confidence") {
    if (onFilter) onFilter(value);
    else setFilterView(value);
  }

  async function retry(page: number) {
    setBusyPage(page);
    setRetryError("");
    try {
      await retryPatientRecordPages(versionId, [page]);
      setFailed((current) => current.filter((item) => item.page_no !== page));
      setRefresh((value) => value + 1);
      onRetry?.();
    } catch (reason) {
      setRetryError(`第 ${page} 页重试未提交：${patientRecordError(reason)}`);
    } finally {
      setBusyPage(null);
    }
  }

  if (progress?.source_kind === "mda_medcase") return <section aria-label="处理进度" className="rounded-lg border p-3 text-sm space-y-2">
    {progress.total_details !== 0 || showEmptySourceMessage ? <strong role="status">{progressText(progress)}</strong> : null}
    <p>读取时间：{patientRecordReadTime(progress.read_at)}</p>
    {progress.total_details !== 0 ? <p>{progress.document_structure?.status === "complete" ? "文书目录已完成，可查阅原文。" : "正在整理文书目录，完成后可查阅原文。"}</p> : null}
    {progress.total_details !== 0 ? <p>原件和版本已冻结。{progress.is_readable ? "可问答、使用技能与逐项检查；结论按实际材料与依据核对。" : "原文与目录尚未就绪，问答、技能与逐项检查不可用。"}</p> : null}
    {facts && progress.total_details !== 0 ? <p>整理分类信息：{factsText}。本次读入的资料不表示医院资料已齐。</p> : null}

    {progress.operation_status === "failed" && canRetry && progress.operation_id ? <Button onClick={() => {
      void retryPatientRecordSnapshot(progress.operation_id!).then(() => { setRefresh(v => v + 1); onRetry?.(); })
        .catch(reason => setError(patientRecordError(reason)));
    }}>重试转录</Button> : null}
    {error ? <p role="alert">{error}</p> : null}
  </section>;

  return (
    <section className="rounded-lg border border-border bg-card p-3 text-sm" aria-label="处理进度">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-1">
        <strong role="status">{progress ? progressText(progress) : "正在读取处理进度…"}</strong>
        {structure && structure.status !== "waiting" ? (
          <span className="text-muted-foreground">整理文书目录：{structureText}</span>
        ) : null}
        {facts ? <span className="text-muted-foreground">整理分类信息：{factsText}</span> : null}
        {quotaPaused && canRetry ? <Button variant="outline" size="sm" onClick={() => {
          void resumePatientRecordFacts(versionId).then(() => { setRefresh((v) => v + 1); onRetry?.(); })
            .catch((reason) => setError(patientRecordError(reason)));
        }}>充值后继续整理</Button> : null}
        {qaIndex ? <span className="text-muted-foreground">问答索引：{indexText}</span> : null}
        <Button variant="ghost" size="sm" onClick={() => setExpanded((value) => !value)}>
          {expanded ? "收起" : "展开"}
        </Button>
        <span className="text-muted-foreground">{quotaPaused ? "充值后点击继续整理" : "关闭页面也会继续处理"}</span>
      </div>
      {error ? (
        <p role="alert" className="mt-2 text-destructive">
          进度暂时无法更新：{error} <Button variant="outline" size="sm" onClick={() => setRefresh((value) => value + 1)}>重试</Button>
        </p>
      ) : null}
      {expanded && progress ? (
        <div className="mt-3 space-y-3 border-t border-border pt-3">
          <ol className="grid gap-1 text-muted-foreground sm:grid-cols-2">
            <li>✓ 原件已接收</li>
            <li>● 逐页识别：{progress.recognition_status === "complete" ? "已结束" : "进行中"}</li>
            <li>{structure?.status === "complete" ? "✓" : structure?.status === "running" ? "●" : "○"}
              整理文书目录：{structureText}</li>
            <li>{facts?.status === "published" ? "✓" : facts?.status === "running" ? "●" : "○"}
              整理分类信息：{factsText}</li>
            {qaIndex ? <li>{qaIndex.status === "complete" ? "✓" : qaIndex.status === "failed" ? "○" : "●"}
              问答索引：{indexText}</li> : null}
          </ol>
          <div className="flex flex-wrap gap-2">
            <Button variant="outline" size="sm" onClick={() => chooseFilter("failed")}>只看失败页</Button>
            <Button variant="outline" size="sm" onClick={() => chooseFilter("low_confidence")}>只看低可信度页</Button>
          </div>
          {filterView && !onFilter ? (
            <div className="rounded border border-border p-2">
              <p className="mb-2">{filterView === "failed" ? "识别失败" : "低可信度"}页面</p>
              {filteredPages.length ? filteredPages.map((item) => (
                <Button key={item.page_no} variant="ghost" size="sm" onClick={() => onPage?.(item.page_no)}>
                  第 {item.page_no} 页 · 看原页
                </Button>
              )) : <p>暂无符合条件的页面。</p>}
            </div>
          ) : null}
          {failedError ? (
            <p role="alert">
              页面清单暂时无法列出：{failedError}
              <Button variant="outline" size="sm" onClick={() => setRefresh((value) => value + 1)}>重试加载</Button>
            </p>
          ) : null}
          {retryError ? <p role="alert" className="text-destructive">{retryError}</p> : null}
          {failed.length ? (
            <ul className="space-y-2" aria-label="失败页">
              {failed.map((item) => (
                <li key={item.page_no} className="flex flex-wrap items-center gap-2 rounded border border-border p-2">
                  <span>第 {item.page_no} 页：{item.failure_reason || "识别未完成"}</span>
                  {canRetry ? (
                    <Button variant="outline" size="sm" disabled={busyPage === item.page_no} onClick={() => void retry(item.page_no)}>
                      {busyPage === item.page_no ? "正在提交…" : "重试"}
                    </Button>
                  ) : null}
                  <Button variant="ghost" size="sm" onClick={() => onPage?.(item.page_no)}>看原页</Button>
                </li>
              ))}
            </ul>
          ) : progress.failed_pages === 0 ? <p>暂无失败页。</p> : null}
          {progress.failed_pages > 500 ? <p>更多失败页请在页面列表查看。</p> : null}
        </div>
      ) : null}
    </section>
  );
}

"use client";

import {PublicationNotice, SegmentPublicationNotice, VerificationStatus, VerificationDetails} from "./PublicationNotice";
import {publicationNoticeText} from "@/lib/publication-notice";
import React, { useEffect, useMemo, useState } from "react";
import Link from "next/link";
import {
  Check,
  ChevronDown,
  ChevronUp,
  Copy,
  Download,
  FileSearch,
  Loader2,
  MessageSquareWarning,
} from "lucide-react";
import { toast } from "sonner";
import { AnswerSourceWorkspace } from "@/components/knowledge-sources/AnswerSourceWorkspace";
import { KnowledgeSourcePreviewDialog } from "@/components/knowledge-sources/KnowledgeSourcePreviewDialog";
import type { KnowledgeGrounding } from "@/lib/knowledge-grounding";
import { downloadControlledPublication, getDocumentChatSource, getKbDocumentDownloadUrl, setDocumentChatFeedback, type KnowledgeSourceMeta } from "@/lib/api";
import {
  controlledHostNoticeText,
  DOCUMENT_FEEDBACK_ISSUES,
  documentAnswerCopyText,
  documentAnswerFailureText,
  type DocumentAnswerEnvelope,
  type ControlledExcerptPublication,
  type DocumentFeedbackState,
  type DocumentRawMatch,
  type DocumentSourceDetail,
  type DocumentSourceRef,
} from "@/lib/document-grounded-chat";
import { buildDocumentWorkbenchBackTarget } from "@/lib/document-distillation-workbench";
import { groupEvidenceForDisplay, type EvidenceDisplayGroup } from "@/lib/evidence-display-groups";
import { recognitionLabel, recognitionNote } from "@/lib/evidence-recognition";
import { cn } from "@/lib/utils";
import { LabelSourceDetails } from "./LabelSourceDetails";
import { ReviewedAnswerText } from "./ReviewedAnswerText";
import { Button } from "@/components/ui/button";
import { Textarea } from "@/components/ui/textarea";
import { Tooltip, TooltipContent, TooltipTrigger } from "@/components/ui/tooltip";

type SourceCardProps = {
  sessionId: string;
  messageId: string;
  kind: "approved" | "raw";
  source: DocumentSourceRef | DocumentRawMatch;
  allowFullSource?: boolean;
};

function sourcePage(source: DocumentSourceRef | DocumentRawMatch): string {
  if ((source as DocumentSourceRef & { page_semantics?: string }).page_semantics === "logical_partition") {
    return "文档/逻辑分区";
  }
  const page = source.page_no;
  return page === null || page === undefined || page === "" ? "页码待核" : `第 ${page} 页`;
}

function sourceLocator(source: DocumentSourceRef | DocumentRawMatch): string {
  if ("section" in source && source.section) return source.section;
  return "";
}

function sourcePreview(kind: "approved" | "raw", source: DocumentSourceRef | DocumentRawMatch): string {
  // Both kinds preview the validated support when the backend bound one, and
  // fall back to the immutable source quote otherwise.
  if (kind === "approved") return source.matched_excerpt || source.quote_text || "";
  if (kind === "raw") return source.matched_excerpt || source.quote_text || "";
  return "";
}

function sourceStructure(source: DocumentSourceRef | DocumentRawMatch) {
  return "structural_ref" in source && source.structural_ref ? source.structural_ref : null;
}

function structureLabel(unitKind?: string): string {
  if (unitKind === "table_row") return "表格行证据";
  if (unitKind === "figure_node") return "流程节点证据";
  if (unitKind === "figure_edge") return "流程连线证据";
  return "";
}

type ControlledExcerpt = ControlledExcerptPublication["excerpts"][number];

function TableEvidenceDisplay({ excerpt }: { excerpt: ControlledExcerpt }) {
  const display = excerpt.structural_ref?.table_context_binding?.display;
  if (!display || display.schema_version !== "document-table-row-display/v1") return null;
  const target = display.target_row?.cells || [];
  if (target.length === 0) return null;
  return (
    <div className="mt-2 overflow-hidden rounded-md border border-border bg-card" data-testid="controlled-table-readable-view">
      {display.captions.length ? (
        <div className="border-b border-faint bg-surface-subtle px-3 py-2 text-sm font-semibold text-foreground">
          {display.captions.join("；")}
        </div>
      ) : null}
      <dl className="grid sm:grid-cols-2">
        {target.map((cell, index) => (
          <div key={`${cell.label}:${index}`} className="border-b border-faint px-3 py-2 sm:odd:border-r">
            {cell.label ? <dt className="text-xs text-muted-foreground">{cell.label}</dt> : null}
            <dd className="mt-0.5 whitespace-pre-wrap text-sm font-medium text-foreground">{cell.value}</dd>
          </div>
        ))}
      </dl>
      {display.linked_footnotes.length || display.whole_table_footnotes.length ? (
        <div className="space-y-1 border-t border-faint px-3 py-2 text-xs leading-5 text-muted-foreground">
          {display.linked_footnotes.map((note, index) => <p key={`linked:${index}`}>本行表注：{note}</p>)}
          {display.whole_table_footnotes.map((note, index) => <p key={`whole:${index}`}>整表说明：{note}</p>)}
        </div>
      ) : null}
      {display.context_rows.length ? (
        <details className="border-t border-faint px-3 py-2 text-xs text-muted-foreground">
          <summary className="cursor-pointer font-medium text-primary">查看相邻原表行（关系待核）</summary>
          <div className="mt-2 space-y-2">
            {display.context_rows.map((row) => (
              <p key={row.row_id}>{row.cells.map((cell) => `${cell.label ? `${cell.label}：` : ""}${cell.value}`).join("；")}</p>
            ))}
          </div>
        </details>
      ) : null}
    </div>
  );
}

function SourceCard({ sessionId, messageId, kind, source, allowFullSource = true }: SourceCardProps) {
  const [expanded, setExpanded] = useState(false);
  const [detail, setDetail] = useState<DocumentSourceDetail | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState("");
  const preview = sourcePreview(kind, source);
  const locator = sourceLocator(source);
  const isLong = preview.length > 260;
  const visibleText = isLong && !expanded ? `${preview.slice(0, 260).trim()}…` : preview;
  const structure = sourceStructure(source);
  const structuralLabel = structureLabel(structure?.unit_kind);

  async function loadFullSource() {
    if (detail) {
      setDetail(null);
      return;
    }
    setLoading(true);
    setError("");
    try {
      setDetail(await getDocumentChatSource(sessionId, messageId, source.source_key));
    } catch (cause) {
      setError(cause instanceof Error ? cause.message : "完整原文加载失败");
    } finally {
      setLoading(false);
    }
  }

  return (
    <div
      className={cn(
        "mt-3 border-l-2 px-3 py-2.5 text-left",
        kind === "approved"
          ? "border-primary bg-surface-subtle"
          : "border-border bg-surface-subtle",
      )}
      data-testid={kind === "approved" ? "approved-source-evidence" : "raw-source-locator"}
    >
      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs">
        <span className={cn("font-semibold", kind === "approved" ? "text-primary" : "text-foreground") }>
          {kind === "approved" ? "已审核知识的原文证据" : "文献原文"}
        </span>
        <span className="text-muted-foreground">{sourcePage(source)}</span>
        {locator ? <span className="text-muted-foreground">· {locator}</span> : null}
        {structuralLabel ? <span className="rounded-full border border-border bg-card px-2 py-0.5 text-foreground">{structuralLabel}</span> : null}
      </div>
      {visibleText ? (
        <blockquote className="mt-2 whitespace-pre-wrap text-[13px] leading-6 text-foreground">
          “{visibleText}”
        </blockquote>
      ) : null}
      <div className="mt-2 flex flex-wrap items-center gap-3">
        {isLong ? (
          <button
            type="button"
            className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline"
            onClick={() => setExpanded((value) => !value)}
          >
            {expanded ? <ChevronUp className="size-3.5" /> : <ChevronDown className="size-3.5" />}
            {expanded ? "收起引文" : "展开完整引文"}
          </button>
        ) : null}
        {allowFullSource ? <button
          type="button"
          className="inline-flex items-center gap-1 text-xs font-medium text-primary hover:underline disabled:opacity-60"
          onClick={() => void loadFullSource()}
          disabled={loading}
        >
          {loading ? <Loader2 className="size-3.5 animate-spin" /> : <FileSearch className="size-3.5" />}
          {detail ? "收起完整原文" : "查看完整原文"}
        </button> : null}
      </div>
      {detail ? (
        <div className="mt-3 border-t border-faint pt-3">
          <div className="mb-1 text-[11px] font-medium text-muted-foreground">
            {detail.complete_block_available ? "完整来源段落" : "已验证引用原文"}
          </div>
          <div className="max-h-72 overflow-y-auto whitespace-pre-wrap pr-2 text-[13px] leading-6 text-foreground">
            {detail.source_text}
          </div>
        </div>
      ) : null}
      {structure?.structure_raw ? (
        <details className="mt-3 border-t border-faint pt-3 text-xs">
          <summary className="cursor-pointer font-medium text-primary">
            查看结构原文（{structure.paired_structure_kind === "html" ? "HTML" : "Mermaid"}）
          </summary>
          <pre className="mt-2 max-h-56 overflow-auto whitespace-pre-wrap break-all rounded bg-card p-2 font-mono text-[11px] leading-5 text-muted-foreground">
            {structure.structure_raw}
          </pre>
        </details>
      ) : null}
      {error ? <div className="mt-2 text-xs text-danger-fg">{error}</div> : null}
    </div>
  );
}

type FeedbackBarProps = {
  sessionId: string;
  envelope: DocumentAnswerEnvelope;
  feedbackCaseHrefBase?: string;
};

const DOCTOR_FEEDBACK_CHOICES = [
  { key: "correct", label: "正确", reaction: "up" as const },
  { key: "partial_answer", label: "部分正确", reaction: "down" as const },
  { key: "wrong_answer", label: "错误", reaction: "down" as const },
  { key: "no_answer", label: "没回答", reaction: "down" as const },
];

function FeedbackBar({ sessionId, envelope, feedbackCaseHrefBase }: FeedbackBarProps) {
  const [feedback, setFeedback] = useState<DocumentFeedbackState | null>(envelope.feedback || null);
  const [formOpen, setFormOpen] = useState(false);
  const [issueType, setIssueType] = useState(envelope.feedback?.issue_type || "citation_mismatch");
  const [note, setNote] = useState(envelope.feedback?.note || "");
  const [saving, setSaving] = useState(false);

  useEffect(() => {
    setFeedback(envelope.feedback || null);
    setIssueType(envelope.feedback?.issue_type || "citation_mismatch");
    setNote(envelope.feedback?.note || "");
  }, [envelope.feedback]);

  const activeReaction = feedback?.status === "active" ? feedback.reaction : null;

  async function save(payload: { reaction: "up" | "down" | "none"; case_type?: string; note?: string }) {
    setSaving(true);
    try {
      const next = await setDocumentChatFeedback(sessionId, envelope.messageId, payload);
      setFeedback(next);
      setFormOpen(false);
      if (payload.reaction === "none") toast.success("已取消本条反馈");
      else if (payload.reaction === "up") toast.success("已记录：本条回答正确");
      else toast.success("问题已记录，可随时修改或取消");
    } catch (cause) {
      toast.error(cause instanceof Error ? cause.message : "反馈保存失败");
    } finally {
      setSaving(false);
    }
  }

  const activeChoice = activeReaction === "up" ? "correct" : activeReaction === "down" ? feedback?.issue_type : null;

  async function copyAnswer() {
    try {
      await navigator.clipboard.writeText(documentAnswerCopyText(envelope.answer));
      toast.success("已复制本条回答");
    } catch {
      toast.error("复制失败");
    }
  }

  async function exportPublication() {
    try {
      await downloadControlledPublication(sessionId, envelope.messageId);
      toast.success("已导出当前已发布版本");
    } catch (cause) {
      toast.error(cause instanceof Error ? cause.message : "导出失败");
    }
  }

  return (
    <div className="mt-3" data-testid="document-answer-feedback">
      <div className="flex items-center gap-1">
        {/* 用户口径（2026-09-26）："增强模式下复制按钮单独起了一行，和之前的医生评价本来在一行……
            复制评价，留增强核验的，指的就是它的位置也不要动" —— 所以这个按钮**放回原位**（与医生评价同一行），
            之前的改法（挪到消息层另起一行）撤销。 */}
        <Tooltip>
          <TooltipTrigger asChild>
            <button
              type="button"
              className="inline-flex size-8 items-center justify-center rounded-sm text-muted-foreground hover:bg-surface-subtle hover:text-foreground"
              onClick={() => void copyAnswer()}
              aria-label="复制本条回答"
            >
              <Copy className="size-4" />
            </button>
          </TooltipTrigger>
          <TooltipContent>复制本条回答</TooltipContent>
        </Tooltip>
        {envelope.answer.publication ? (
          <Tooltip>
            <TooltipTrigger asChild>
              <button
                type="button"
                className="inline-flex size-8 items-center justify-center rounded-sm text-muted-foreground hover:bg-surface-subtle hover:text-foreground"
                onClick={() => void exportPublication()}
                aria-label="导出已发布版本"
              >
                <Download className="size-4" />
              </button>
            </TooltipTrigger>
            <TooltipContent>导出已发布版本</TooltipContent>
          </Tooltip>
        ) : null}
        <span className="ml-1 text-xs text-muted-foreground">医生评价：</span>
        {DOCTOR_FEEDBACK_CHOICES.map((choice) => (
          <button
            key={choice.key}
            type="button"
            className={cn(
              "rounded-full border px-2.5 py-1 text-xs hover:bg-surface-subtle",
              activeChoice === choice.key
                ? choice.reaction === "up" ? "border-success-border bg-success-bg text-success-fg" : "border-warning-border bg-warning-bg text-warning-fg"
                : "border-border text-muted-foreground",
            )}
            onClick={() => {
              if (activeChoice === choice.key) {
                void save({ reaction: "none" });
              } else if (choice.reaction === "up") {
                void save({ reaction: "up" });
              } else {
                setIssueType(choice.key);
                setFormOpen(true);
              }
            }}
            disabled={saving}
            aria-pressed={activeChoice === choice.key}
          >
            {choice.label}
          </button>
        ))}
        {saving ? <Loader2 className="ml-1 size-3.5 animate-spin text-muted-foreground" /> : null}
        {activeReaction === "down" ? (
          <>
            <button
              type="button"
              className="ml-1 text-xs font-medium text-primary hover:underline"
              onClick={() => setFormOpen((value) => !value)}
            >
              修改反馈
            </button>
            {feedbackCaseHrefBase && feedback?.remediation_case_id ? <Link className="ml-2 text-xs font-medium text-primary hover:underline" href={`${feedbackCaseHrefBase}${encodeURIComponent(feedback.remediation_case_id)}`}>查看处理进度</Link> : null}
          </>
        ) : null}
      </div>

      {formOpen ? (
        <div className="mt-2 max-w-xl border border-border bg-surface px-3 py-3 text-left shadow-sm">
          <div className="mb-2 flex items-center gap-2 text-sm font-medium">
            <MessageSquareWarning className="size-4 text-danger-fg" />
            这条回答有什么问题？
          </div>
          <div className="grid gap-2 sm:grid-cols-2">
            {DOCUMENT_FEEDBACK_ISSUES.filter((issue) => !["partial_answer", "wrong_answer", "no_answer"].includes(issue.value)).map((issue) => (
              <label key={issue.value} className="flex cursor-pointer items-center gap-2 text-sm">
                <input
                  type="radio"
                  name={`document-feedback-${envelope.messageId}`}
                  value={issue.value}
                  checked={issueType === issue.value}
                  onChange={() => setIssueType(issue.value)}
                />
                {issue.label}
              </label>
            ))}
          </div>
          <Textarea
            className="mt-3 min-h-20 resize-y text-sm"
            value={note}
            onChange={(event) => setNote(event.target.value)}
            placeholder="可选：补充说明具体哪里不对"
            maxLength={2000}
          />
          <div className="mt-3 flex items-center gap-2">
            <button
              type="button"
              className="inline-flex h-8 items-center gap-1.5 rounded-sm bg-primary px-3 text-sm font-medium text-primary-foreground hover:opacity-90 disabled:opacity-60"
              onClick={() => void save({ reaction: "down", case_type: issueType, note })}
              disabled={saving}
            >
              <Check className="size-4" />
              保存反馈
            </button>
            <button
              type="button"
              className="h-8 px-2 text-sm text-muted-foreground hover:text-foreground"
              onClick={() => setFormOpen(false)}
              disabled={saving}
            >
              取消
            </button>
          </div>
        </div>
      ) : null}
    </div>
  );
}

export function reviewedComposableAnswerBody(envelope: DocumentAnswerEnvelope): React.ReactNode | null {
  const publications = envelope.publications || [];
  if (!publications.length) return null;
  const boundary = "固定状态：仅完成当前问题下的资料支持复核；未判断医学安全性或患者适用性。";
  // Exact Host template only. Mixed task outputs and unknown versions retain
  // their original renderer; never strip arbitrary strings from assistant text.
  if (envelope.answer.answer_text !== `## 资料结果\n\n${publications.map((p) => p.body_markdown).join("\n\n")}`
      || publications.some((p) => !("segments" in p)
        || p.body_markdown !== `资料解释${publicationNoticeText(p.publication_issues)}\n\n${p.segments.map((s) => s.text + publicationNoticeText(p.publication_issues,s.segment_id)).join("\n\n")}${controlledHostNoticeText(p)}\n\n${boundary}${recognitionNote(p.evidence_status_by_source_ref, p.excerpts)}`)) return null;
  return (
    <div className="space-y-5" data-testid="reviewed-composable-answer">
      {publications.map((p) => "segments" in p ? (
        <article key={p.publication_hash} data-publication-hash={p.publication_hash} className="min-w-0 space-y-5">
          <VerificationStatus outcome={p.publication_outcome} issues={p.publication_issues}/>
          {p.segments.filter(segment=>!p.publication_issues?.some(issue=>issue.segment_id===segment.segment_id&&issue.verdict==='conflict')).map((segment) => <div key={segment.segment_id}
            data-evidence-source-refs={JSON.stringify(segment.evidence_source_refs)}
            ><ReviewedAnswerText text={segment.text} /><SegmentPublicationNotice segmentId={segment.segment_id} issues={p.publication_issues}/></div>)}
          <VerificationDetails><PublicationNotice outcome={p.publication_outcome} issues={p.publication_issues}/>{controlledHostNoticeText(p) ? <p data-testid="host-owned-notice" className="whitespace-pre-wrap text-sm leading-7">{controlledHostNoticeText(p).trim()}</p> : null}
          {p.evidence_status_by_source_ref ? <p className="border-l-2 border-border pl-3 whitespace-pre-wrap text-xs leading-6 text-muted-foreground">{recognitionNote(p.evidence_status_by_source_ref, p.excerpts).trim()}</p> : null}</VerificationDetails>
        </article>
      ) : null)}
      <p className="border-t border-faint pt-2 text-xs leading-5 text-muted-foreground">资料支持已复核；未判断医学安全性或患者适用性。</p>
    </div>
  );
}

function GroupedEvidence({ group, sessionId, messageId, variant = "composable" }: { group: EvidenceDisplayGroup; sessionId: string; messageId: string; variant?: "composable" | "explanation" | "excerpt" }) {
  const { rows, document: owner } = group;
  const displays = rows.map(({ excerpt }) => excerpt.structural_ref?.table_context_binding?.display);
  const labels = [...new Set(displays.flatMap((display) => display?.target_row.cells.map((cell) => cell.label) || []))];
  // Align only explicit, uniquely named fields. Missing fields stay missing;
  // this must not fill down a population/type from a neighbouring source row.
  const tabular = group.table && labels.length > 0 && displays.every((display) => display
    && display.target_row.cells.length > 0 && display.target_row.cells.every((cell) => !!cell.label)
    && new Set(display.target_row.cells.map((cell) => cell.label)).size === display.target_row.cells.length);
  const captions = [...new Set(displays.flatMap((display) => display?.captions || []))];
  const pages = [...new Set(rows.map(({ excerpt }) => excerpt.page_no))].filter((page): page is number => page !== null).sort((a, b) => a - b);
  const sourceTarget = owner?.source_file_id
    ? buildDocumentWorkbenchBackTarget({ entry: "library", libraryFileId: owner.source_file_id }) : null;
  return (
    <details open={variant === "excerpt" || undefined} className="min-w-0 border-l-2 border-primary/35 pl-3" data-testid="composable-evidence-group">
      <summary className="cursor-pointer text-sm leading-6 text-muted-foreground">
        <span className="font-medium text-foreground">{captions.join("；") || (group.table ? "原表相关内容" : group.label || "正文原文")}</span>
        <span className="ml-2 text-xs">{owner?.document_title || "未命名文档"} · {pages.length ? `第 ${pages.join("、")} 页 · ` : ""}{rows.length} {group.table ? "行" : "条引用"}</span>
      </summary>
      {group.unresolved ? <p className="mt-2 text-xs text-muted-foreground">组织关系未确认；未补充章节或连续性关系。</p> : null}
      {group.table ? rows.map(({ recognition, sourceRefs }, i) => (
        <div key={sourceRefs.join(":")} className="mt-2 text-xs text-muted-foreground" data-testid="evidence-recognition">
          第 {i + 1} 行：{recognitionLabel(recognition)}
          {recognition?.schema_version === "document-evidence-recognition/v2" && recognition.issue_codes.length > 0 ? <p className="text-xs text-muted-foreground">PDF 文字层核对未确认一致，本次采用 MinerU 识别结果。</p> : null}
          {recognition?.schema_version === "document-evidence-recognition/v1" && (recognition.issue_codes.length > 0 || recognition.matrix_status === "untrusted") ? (
            <details><summary className="cursor-pointer">结构待核验</summary>
              <p>表头或行列关系以程序识别为准，不代表已人工确认。</p>
              <p>结构：{recognition.structure_status}；矩阵：{recognition.matrix_status}；问题码：{recognition.issue_codes.join("、") || "无"}</p>
              {recognition.empty_cell_ids.length ? <p>存在空单元格，不能补齐符号或推断否定结论。</p> : null}
            </details>
          ) : null}
        </div>
      )) : null}
      {tabular ? (
        <div className="mt-3 overflow-x-auto rounded-md border border-border bg-card">
          <table className="w-full text-left text-sm" data-testid="grouped-evidence-table">
            <thead className="bg-surface-subtle"><tr>{labels!.map((label, i) => <th key={i} className="border-b border-border px-3 py-2 font-medium">{label || `原表第 ${i + 1} 列`}</th>)}</tr></thead>
            <tbody>{rows.map(({ excerpt, sourceRefs }, i) => (
              <tr key={sourceRefs.join(":")} data-testid="composable-evidence-source" data-source-refs={JSON.stringify(sourceRefs)} data-content-hash={excerpt.content_hash}>
                {labels.map((label) => {
                  const cell = displays[i]!.target_row.cells.find((item) => item.label === label);
                  return <td key={label} className="min-w-28 whitespace-pre-wrap border-b border-faint px-3 py-2 align-top leading-6">{cell ? cell.value : <span title="该证据行未提供此字段" className="text-muted-foreground">—</span>}</td>;
                })}
              </tr>
            ))}</tbody>
          </table>
        </div>
      ) : <div className="mt-3 text-sm leading-7">{rows.map(({ excerpt, sourceRefs, relation }, index) => (
        <div key={sourceRefs.join(":")} className="contents"
          data-testid={variant === "excerpt" ? "controlled-source-excerpt-unit" : variant === "explanation" ? "controlled-source-explanation-evidence" : "composable-evidence-source"}
          data-source-refs={JSON.stringify(sourceRefs)} data-source-ref={excerpt.source_ref}
          data-document-id={owner?.document_id} data-parse-run-id={owner?.parse_run_id}
          data-projection-id={owner?.projection_id} data-source-locator={excerpt.locator}
          data-reading-relation={relation}>
          {index > 0 && relation !== "continuous" && relation !== "continuation" ? <span className="block h-3" aria-hidden="true" /> : null}
          {relation === "gap" ? <p className="my-2 border-t border-dashed border-border pt-2 text-xs text-muted-foreground">非连续摘录 · 中间有未引用内容</p> : null}
          {relation === "paragraph" && excerpt.source_type !== "heading" && rows[index - 1]?.excerpt.source_type !== "heading" ? <p className="mb-1 text-xs text-muted-foreground">不同原文段落</p> : null}
          {relation === "continuation" ? <span className="mx-1 text-xs text-muted-foreground">〔续段 · 第 {excerpt.page_no} 页〕</span> : null}
          <TableEvidenceDisplay excerpt={excerpt} />
          {!excerpt.structural_ref?.table_context_binding?.display
            ? <span className={`${group.organized && variant !== "excerpt" ? "whitespace-normal" : "whitespace-pre-wrap"} break-words ${excerpt.source_type === "heading" ? "font-semibold" : ""}`}
                data-testid={variant === "excerpt" ? "controlled-source-excerpt-text" : undefined}
                data-content-hash={excerpt.content_hash}>{excerpt.text}</span> : null}
        </div>
      ))}</div>}
      {tabular ? [...new Set(displays.flatMap((display, i) => [
        ...(display?.linked_footnotes || []).map((note) => `第 ${i + 1} 项证据行的表注：${note}`),
        ...(display?.whole_table_footnotes || []).map((note) => `整表说明：${note}`),
      ]))].map((note) => <p key={note} className="mt-2 whitespace-pre-wrap text-xs leading-5 text-muted-foreground">{note}</p>) : null}
      {group.table ? <p className="mt-2 text-xs text-muted-foreground">仅展示已引用的原表行；合组不表示跨行关系或患者适用性已核验。各行表注及上下文见完整原文。</p> : null}
      <details className="mt-3 text-xs text-muted-foreground">
        <summary className="cursor-pointer font-medium text-primary">完整原文与逐条出处{variant !== "composable" ? " · 技术详情" : ""}</summary>
        {rows.map(({ excerpt, sourceRefs }) => (
          <div key={sourceRefs.join(":")} className="mt-3 border-t border-faint pt-2">
            <p>{excerpt.page_no != null ? `第 ${excerpt.page_no} 页 · ` : ""}{excerpt.locator}</p>
            {excerpt.source_type === "label_package" && excerpt.source_metadata && <LabelSourceDetails sessionId={sessionId} messageId={messageId} sourceRef={excerpt.source_ref} metadata={excerpt.source_metadata}/> }
            <pre className="mt-1 whitespace-pre-wrap break-words leading-6" data-content-hash={excerpt.content_hash}>{excerpt.text}</pre>
            {excerpt.structural_ref?.table_context_binding?.display?.context_rows.map((row) => (
              <p key={row.row_id} className="mt-1 whitespace-pre-wrap">相邻原表行（关系待核）：{row.cells.map((cell) => `${cell.label}：${cell.value}`).join("；")}</p>
            ))}
            {sourceRefs.map((ref) => <p key={ref} className="mt-1 break-all" data-source-ref={ref}>来源标识：{ref}</p>)}
          </div>
        ))}
      </details>
      {sourceTarget ? <Link className="mt-2 inline-block text-xs font-medium text-primary hover:underline" href={sourceTarget}>{variant === "composable" ? "打开对应资料" : "返回资料"}</Link> : null}
    </details>
  );
}

// Name the documents only when the scope is a short, user-chosen set; a whole-library
// scope would otherwise dump hundreds of file names under an unanswered question.
const LOOKUP_SCOPE_NAMED_LIMIT = 3;

function lookupScopeLabel(publication: { documents?: Array<{ document_title?: string }>; document?: { document_title?: string } }) {
  const documents = publication.documents || (publication.document ? [publication.document] : []);
  if (!documents.length) return "本次授权资料范围";
  if (documents.length > LOOKUP_SCOPE_NAMED_LIMIT) return `全部可用资料，共 ${documents.length} 份`;
  return documents.map((doc) => doc.document_title || "未命名文档").join("、");
}

/**
 * 一份发布（publication）→ 一个新引用块需要的 grounding。
 *
 * 用户口径（2026-09-26）："比如有两个文献引用的标题" —— 之前是按 groupEvidenceForDisplay 的
 * **分组**逐个渲染引用块，同一份发布里有两个文档就出两个「引用文献 N 份」标题。这里把该发布下
 * 所有分组的切片并成**一个** grounding，由 AnswerSourceWorkspace 按 document_id 自己分组出卡。
 */
function composablePublicationGrounding(
  publication: NonNullable<DocumentAnswerEnvelope["publications"]>[number],
  evidenceDisplay: DocumentAnswerEnvelope["evidenceDisplay"],
  messageId: string,
): KnowledgeGrounding {
  const sources: KnowledgeGrounding["sources"] = [];
  for (const group of groupEvidenceForDisplay(publication, evidenceDisplay, messageId)) {
    for (const { excerpt } of group.rows) {
      sources.push({
        source_ref: excerpt.source_ref,
        source_kind: "kb",
        document_id: group.document?.document_id || excerpt.source_ref,
        document_name: group.document?.document_title || "未命名文档",
        chunk_id: excerpt.chunk_id ?? null,
        page_no: excerpt.page_no ?? null,
        locator_kind: excerpt.page_no != null ? "page" : "chunk",
        excerpt: excerpt.text || null,
        usage: "citation",
        runtime_owner: "document_grounded",
        origin_run_id: null,
      });
    }
  }
  return { status: "used", scope: "", sources };
}

export function ComposableEvidenceActions({
  sessionId,
  envelope,
  feedbackCaseHrefBase,
}: FeedbackBarProps) {
  const publications = envelope.publications || (
    envelope.answer.publication ? [envelope.answer.publication] : []
  );
  // 「查看原文」的 PDF 预览：复用普通问答那条的弹窗（用户口径 2026-09-26："查看原文在我理解
  // 就是打开 PDF 原文"）。这里按引用标识查到它所属文档，走"按文档打开"那条直通入口。
  const [previewSource, setPreviewSource] = useState<{ docId: string; title: string; page: number | null } | null>(null);
  const sourceIndex = useMemo(() => {
    const index = new Map<string, { docId: string; title: string; page: number | null }>();
    for (const publication of publications) {
      for (const group of groupEvidenceForDisplay(publication, envelope.evidenceDisplay, envelope.messageId)) {
        const docId = String(group.document?.document_id || "").trim();
        if (!docId) continue;
        const title = String(group.document?.document_title || "").trim() || "原文预览";
        for (const { excerpt } of group.rows) {
          index.set(String(excerpt.source_ref), { docId, title, page: typeof excerpt.page_no === "number" ? excerpt.page_no : null });
        }
      }
    }
    return index;
  }, [publications, envelope.evidenceDisplay, envelope.messageId]);
  return (
    <div data-testid="composable-evidence-actions">
      {/* 用户口径（2026-09-26）："那个复制那一行啊，放在引用的上面，就是正文回复的下面" ——
          反馈条（复制 / 导出 / 医生评价）从引用块**下面**挪到**上面**，紧接在正文回复之后。
          上游那版把引用块放在反馈条之前（本地不采纳：同一段引用块在下面已有一份，且顺序按本地口径）。 */}
      <FeedbackBar
        sessionId={sessionId}
        envelope={envelope}
        feedbackCaseHrefBase={feedbackCaseHrefBase}
      />
      <div className="mt-4 space-y-4" data-testid="composable-evidence-sources">
        {publications.map((publication, publicationIndex) => {
          // 用户口径（2026-09-26）："你现在新增的这个核验问答的文献引用细节到处都出错，
          // 比如有两个文献引用的标题，包括背景颜色也不一样" ——
          // 根因：之前是**按证据分组**各渲染一个 AnswerSourceWorkspace（同一份发布里有几个分组
          // 就出几个「引用文献」标题），外面还套了一层灰底圆角盒。
          // 现在：每份发布只渲染**一个**引用块（把该发布下所有分组的切片并进去），去掉灰底盒。
          const grounding = composablePublicationGrounding(publication, envelope.evidenceDisplay, envelope.messageId);
          return (
            <section
              key={`${publication.publication_hash}:${publicationIndex}`}
              data-testid="composable-evidence-publication"
              data-publication-hash={publication.publication_hash}
            >
              {/* 用户口径（2026-09-26）："资料依据 这个板块可以去掉吧，感觉没什么用" ——
                  单份发布时不再渲染这个标题（下面「引用文献 N 份」已经说明是什么了）；
                  多份发布时才保留「资料依据 N」用来区分；未发布的仍显示「查阅范围」。 */}
              {publication.status !== "published" || publications.length > 1 ? (
                <p className="text-sm font-semibold text-foreground">
                  {publication.status !== "published" ? "查阅范围" : `资料依据 ${publicationIndex + 1}`}
                </p>
              ) : null}
              {publication.status !== "published" ? (
                <p className="mt-1 text-xs text-muted-foreground">
                  {/* 上游新增（2026-10 合并）：只对短名单逐个列文件名，整库范围只报数量。 */}
                  {lookupScopeLabel(publication)}
                </p>
              ) : null}
              {grounding.sources.length > 0 ? (
                <AnswerSourceWorkspace
                  grounding={grounding}
                  onSelectRef={() => { /* 选中态由正文里的引用角标驱动 */ }}
                  onOpenOriginal={(sourceRef) => {
                    const hit = sourceIndex.get(sourceRef);
                    if (hit) setPreviewSource(hit);
                  }}
                />
              ) : null}
            </section>
          );
        })}
      </div>
      {/* 「查看原文」的 PDF 预览弹窗（复用普通问答那条的组件）。 */}
      {previewSource ? (
        <KnowledgeSourcePreviewDialog
          open
          onOpenChange={(next) => { if (!next) setPreviewSource(null); }}
          owner={null}
          sourceRef={null}
          initialPage={previewSource.page}
          docTitle={previewSource.title}
          documentSource={{
            url: getKbDocumentDownloadUrl(previewSource.docId),
            meta: {
              source_kind: "kb_document",
              source_id: previewSource.docId,
              original_name: previewSource.title,
              content_type: "application/pdf",
              preview_supported: "pdf",
              etag: "",
              content_length: null,
            } satisfies KnowledgeSourceMeta,
          }}
        />
      ) : null}
    </div>
  );
}

export function DocumentGroundedAnswerCard({
  sessionId,
  envelope,
  feedbackEnabled = true,
  allowFullSource = true,
  feedbackCaseHrefBase,
  onRequestModelGeneral,
  modelGeneralSubmitting = false,
}: {
  sessionId: string;
  envelope: DocumentAnswerEnvelope;
  feedbackEnabled?: boolean;
  allowFullSource?: boolean;
  feedbackCaseHrefBase?: string;
  onRequestModelGeneral?: () => void;
  modelGeneralSubmitting?: boolean;
}) {
  const { answer } = envelope;
  const controlledPublication =
    answer.contract_version === "document-source-excerpt-answer/v1"
      ? answer.publication
      : null;
  const controlledExcerpt = controlledPublication?.mode === "controlled_full_unit_excerpt"
    ? controlledPublication
    : null;
  const controlledExplanation = controlledPublication?.mode === "controlled_limited_source_explanation"
    ? controlledPublication
    : null;
  const modelGeneral = answer.answer_status === "model_general_answer"
    || answer.answer_origin === "model_general_knowledge";
  const partialWithMissing = (
    answer.answerability === "partial" || answer.answer_status === "partial"
  ) && Boolean(answer.missing_information);
  const groundedFacts = answer.contract_version === "grounded_fact_set/v1";
  const evidenceReview = answer.answer_status === "evidence_review_required";
  const failureText = documentAnswerFailureText(answer);
  const evidenceValidationFailed = Boolean(failureText);
  const modern = Boolean(
    groundedFacts
    || evidenceValidationFailed
    || answer.answerability
    || answer.answer_text
    || answer.evidence_tier,
  );
  const approved = !modern && answer.answer_status === "covered_by_approved_knowledge";
  const multiApproved = answer.answer_status === "covered_by_approved_multi_document_knowledge";
  const gap = !modern && answer.answer_status === "possible_distillation_gap";
  const hasFormalAnswerContent = (
    answer.answerability === "direct"
    || answer.answerability === "partial"
    || [
      "answered",
      "partial",
      "covered_by_approved_knowledge",
      "covered_by_approved_multi_document_knowledge",
      "possible_distillation_gap",
    ].includes(answer.answer_status)
    || Boolean(answer.answer_text?.trim())
  );
  const showRelatedEvidence = (
    answer.related_evidence?.status === "available"
    && answer.related_evidence.items.length > 0
    && !hasFormalAnswerContent
  );
  const heading = groundedFacts
    ? "结构化事实抽取"
    : controlledExplanation
    ? "资料解释"
    : controlledExcerpt
      ? "受控原文摘录"
    : modelGeneral
    ? "模型通用知识补充"
    : evidenceReview
    ? "相关文献原文"
    : modern
    ? evidenceValidationFailed
      ? answer.decision_status === "contract_invalid"
        ? "证据引用校验失败"
        : "回答生成未完成"
      : answer.answer_status === "partial"
      ? "文档只能回答部分内容"
      : answer.answer_status === "needs_clarification"
        ? "需要进一步明确"
        : answer.answer_status === "evidence_conflict"
          ? "文献依据存在冲突"
          : answer.evidence_tier === "approved_knowledge"
            ? "基于已审核知识"
            : answer.evidence_tier === "mixed"
              ? "基于已审核知识与文献原文"
              : answer.evidence_tier === "source_document"
                ? "基于文献原文"
                : answer.answer_status === "not_found_in_selected_documents"
                  ? "所选文档未检索到足够依据"
                  : "当前文档未检索到足够依据"
    : approved
    ? "基于已审核知识"
    : multiApproved
      ? "基于多份文档的已审核知识"
      : gap
        ? "可能存在蒸馏遗漏"
        : answer.answer_status === "not_found_in_selected_documents"
          ? "所选文档暂未检索到依据"
          : "文档内暂未检索到依据";
  const headerTone = evidenceValidationFailed
    ? "text-warning-fg"
    : modelGeneral
    ? "text-warning-fg"
    : evidenceReview
    ? "text-primary"
    : approved || multiApproved || answer.evidence_tier === "approved_knowledge"
    ? "text-success-fg"
    : gap || answer.evidence_tier === "source_document"
      ? "text-primary"
      : "text-muted-foreground";

  const approvedSources = useMemo(
    () => answer.knowledge_citations.flatMap((citation) => citation.source_refs),
    [answer.knowledge_citations],
  );

  return (
    <div className="min-w-0 text-left" data-testid="document-grounded-answer">
      <div className="flex flex-wrap items-baseline gap-x-3 gap-y-1 border-b border-faint pb-2">
        <span className={cn("text-sm font-semibold", headerTone)}>{heading}</span>
        {modelGeneral ? (
          <span className="rounded-full bg-warning-bg px-2 py-0.5 text-xs text-warning-fg">未经当前文献验证</span>
        ) : null}
        {modern && answer.evidence_tier === "source_document" ? (
          <span className="text-xs text-muted-foreground">尚未整理为已审核知识</span>
        ) : null}
        {!evidenceValidationFailed && (
          modelGeneral
          || ((approved || multiApproved || modern) && answer.evidence_tier !== "none")
        ) ? (
          <span className="text-xs text-muted-foreground">不替代患者个体化临床判断。</span>
        ) : null}
      </div>

      {controlledExplanation ? (
        <div
          className="mt-3"
          data-testid="controlled-source-explanation-publication"
          data-controlled-message-id={envelope.messageId}
          data-publication-hash={controlledExplanation.publication_hash}
          data-template-version={controlledExplanation.template_version}
        >
          <div className="mt-4 space-y-5">
            <VerificationStatus outcome={controlledExplanation.publication_outcome} issues={controlledExplanation.publication_issues}/>
            {controlledExplanation.segments.filter(segment=>!controlledExplanation.publication_issues?.some(issue=>issue.segment_id===segment.segment_id&&issue.verdict==='conflict')).map((segment) => (
              <div
                key={segment.segment_id}
                className="min-w-0"
                data-testid="controlled-source-explanation-segment"
                data-evidence-source-refs={segment.evidence_source_refs.join(",")}
              >
                <ReviewedAnswerText text={segment.text} />
                <SegmentPublicationNotice segmentId={segment.segment_id} issues={controlledExplanation.publication_issues}/>
              </div>
            ))}
          </div>
          <VerificationDetails><PublicationNotice outcome={controlledExplanation.publication_outcome} issues={controlledExplanation.publication_issues}/><p>当前回答仅核对资料支持范围，未判断患者个体适用性。</p>{controlledHostNoticeText(controlledExplanation) ? <p data-testid="host-owned-notice" className="mt-3 whitespace-pre-wrap text-sm leading-7">{controlledHostNoticeText(controlledExplanation).trim()}</p> : null}
          {controlledExplanation.evidence_status_by_source_ref ? <p className="mt-3 whitespace-pre-wrap text-xs leading-5 text-muted-foreground">{recognitionNote(controlledExplanation.evidence_status_by_source_ref, controlledExplanation.excerpts).trim()}</p> : null}</VerificationDetails>
          <details className="mt-4">
            <summary className="cursor-pointer text-sm font-medium text-primary">查看核验原文</summary>
            <div className="mt-3 space-y-4">
              {groupEvidenceForDisplay(controlledExplanation, envelope.evidenceDisplay, envelope.messageId).map((group) => (
                <GroupedEvidence key={group.key} group={group} sessionId={sessionId} messageId={envelope.messageId} variant="explanation" />
              ))}
            </div>
          </details>
        </div>
      ) : controlledExcerpt ? (
        <div
          className="mt-3"
          data-testid="controlled-source-excerpt-publication"
          data-controlled-message-id={envelope.messageId}
          data-publication-hash={controlledExcerpt.publication_hash}
          data-template-version={controlledExcerpt.template_version}
          data-publication-status={controlledExcerpt.status}
        >
          {controlledExcerpt.status === "published" ? (
            <>
              <div className="flex flex-wrap gap-2 text-xs">
                <span className="rounded-full bg-success-bg px-2 py-1 text-success-fg">资料定位成功</span>
                <span className="rounded-full bg-warning-bg px-2 py-1 text-warning-fg">待医生评价</span>
              </div>
              <p className="mt-2 text-sm leading-7 text-muted-foreground">以下为完整核验原文，尚未进行资料解释或患者适用性判断。</p>
              <div className="mt-3 space-y-4">
                {groupEvidenceForDisplay(controlledExcerpt, envelope.evidenceDisplay, envelope.messageId).map((group) => (
                <GroupedEvidence key={group.key} group={group} sessionId={sessionId} messageId={envelope.messageId} variant="excerpt" />
              ))}
              </div>
            </>
          ) : (
            <p className="whitespace-pre-wrap text-sm leading-7 text-muted-foreground">
              {controlledExcerpt.body_markdown}
            </p>
          )}
        </div>
      ) : modern ? (
        <div className="mt-3">
          {failureText ? (
            <p className="text-sm leading-7 text-warning-fg">{failureText}</p>
          ) : evidenceReview ? (
            <p className="text-sm leading-7 text-muted-foreground">
              已检索到与问题相关的文献内容，但当前未生成结论性回答。请结合原文核对，或进一步缩小问题范围。
            </p>
          ) : answer.answer_text ? (
            <p className="whitespace-pre-wrap text-[15px] leading-7 text-foreground">{answer.answer_text}</p>
          ) : answer.answer_status === "needs_clarification" && answer.clarifying_question ? (
            <p className="text-[15px] leading-7 text-foreground">{answer.clarifying_question}</p>
          ) : answer.answer_status === "evidence_conflict" ? (
            <p className="text-sm leading-7 text-foreground">检索到的直接依据存在冲突，当前不能合并为一个可靠结论。</p>
          ) : (
            <p className="text-sm leading-7 text-muted-foreground">
              {answer.answer_status === "not_found_in_selected_documents" ? "所选文档" : "当前文档"}
              未检索到足够依据。这不代表文档一定没有相关内容。
            </p>
          )}
          {showRelatedEvidence ? (
            <section
              className="mt-4 border border-border bg-surface-subtle px-4 py-3"
              data-testid="related-evidence-preview"
            >
              <h3 className="text-sm font-semibold text-foreground">
                {evidenceReview ? "相关文献节选" : "相关原文（尚未形成可验证答案）"}
              </h3>
              <p className="mt-1 text-xs leading-5 text-muted-foreground">
                {evidenceReview
                  ? "以下均为文献原文节选，不是正式引用，也不代表完整医学结论。"
                  : "以下内容是检索到的原文片段，不代表完整医学结论，请结合原文上下文核对。"}
              </p>
              <div className="mt-3 space-y-3">
                {answer.related_evidence?.items.map((item) => {
                  const fileId = String(item.source_identity.file_id || "").trim();
                  const libraryTarget = fileId
                    ? buildDocumentWorkbenchBackTarget({ entry: "library", libraryFileId: fileId })
                    : null;
                  return (
                    <article key={item.candidate_id} className="border-l-2 border-border pl-3">
                      <div className="flex flex-wrap items-center gap-x-2 gap-y-1 text-xs text-muted-foreground">
                        <span className="font-medium text-foreground">{item.doc_title || "未命名文档"}</span>
                        <span>{item.page_no == null || item.page_no === "" ? "页码待核" : `第 ${item.page_no} 页`}</span>
                        {evidenceReview || item.excerpt_truncated ? (
                          <span className="rounded-full border border-border bg-card px-1.5 py-0.5">节选</span>
                        ) : null}
                        {libraryTarget ? (
                          <Link
                            className="font-medium text-primary hover:underline"
                            href={libraryTarget}
                          >
                            查看文档
                          </Link>
                        ) : null}
                      </div>
                      <blockquote className="mt-2 whitespace-pre-wrap text-[13px] leading-6 text-foreground">
                        “{item.exact_excerpt}”
                      </blockquote>
                    </article>
                  );
                })}
              </div>
            </section>
          ) : null}
          {answer.answer_status === "partial" && answer.missing_information ? (
            <p className="mt-2 text-sm leading-6 text-muted-foreground">尚不能确定：{answer.missing_information}</p>
          ) : null}
          {groundedFacts && answer.coverage ? (
            <div className="mt-3 flex flex-wrap gap-x-4 gap-y-1 border-y border-faint py-2 text-xs text-muted-foreground">
              <span>已处理 {answer.coverage.processed_units ?? 0}/{answer.coverage.eligible_units ?? 0} 个原文单元</span>
              <span>{answer.coverage.complete ? "覆盖完整" : "覆盖不完整"}</span>
              <span>待复核 {(answer.grounded_facts || []).filter((fact) => fact.status !== "verified").length}</span>
            </div>
          ) : null}
          {groundedFacts && answer.grounded_facts?.length ? (
            <div className="mt-3 overflow-hidden border border-faint">
              <div className="grid grid-cols-[6rem_minmax(0,1fr)_5rem] bg-surface-subtle px-3 py-2 text-xs font-medium text-muted-foreground">
                <span>类型</span><span>结构化事实</span><span>状态</span>
              </div>
              {answer.grounded_facts.map((fact) => (
                <div key={fact.fact_id} className="grid grid-cols-[6rem_minmax(0,1fr)_5rem] items-start border-t border-faint px-3 py-2 text-sm">
                  <span className="text-muted-foreground">{fact.fact_type}</span>
                  <span className="break-words pr-3">{String(fact.value.text || JSON.stringify(fact.value))}</span>
                  <span className={fact.status === "verified" ? "text-success-fg" : "text-warning-fg"}>
                    {fact.status === "verified" ? "已验证" : "待复核"}
                  </span>
                </div>
              ))}
            </div>
          ) : null}
          {answer.knowledge_citations.length || answer.raw_block_matches.length ? (
            <details className="mt-4 border-t border-faint pt-3">
              <summary className="cursor-pointer text-sm font-medium text-primary">查看依据</summary>
              <div className="mt-2">
                {answer.knowledge_citations.flatMap((citation) => citation.source_refs).map((source, index) => (
                  <SourceCard
                    key={source.source_key || `approved-${index}`}
                    sessionId={sessionId}
                    messageId={envelope.messageId}
                    kind="approved"
                    source={source}
                    allowFullSource={allowFullSource}
                  />
                ))}
                {answer.raw_block_matches.map((source, index) => (
                  <SourceCard
                    key={source.source_key || `raw-${index}`}
                    sessionId={sessionId}
                    messageId={envelope.messageId}
                    kind="raw"
                    source={source}
                    allowFullSource={allowFullSource}
                  />
                ))}
              </div>
            </details>
          ) : null}
        </div>
      ) : null}

      {approved ? (
        <div className="mt-3 space-y-5">
          {answer.knowledge_citations.map((citation, index) => (
            <section key={citation.item_id || index}>
              <div className="flex gap-2 text-[15px] leading-7">
                <span className="shrink-0 font-semibold text-primary">{index + 1}.</span>
                <p className="font-medium text-foreground">{citation.claim_text}</p>
              </div>
              {citation.source_refs.map((source, sourceIndex) => (
                <SourceCard
                  key={source.source_key || sourceIndex}
                  sessionId={sessionId}
                  messageId={envelope.messageId}
                  kind="approved"
                  source={source}
                  allowFullSource={allowFullSource}
                />
              ))}
            </section>
          ))}
          {approvedSources.length === 0 ? (
            <p className="text-sm text-danger-fg">该结论缺少可展示的已验证原文，已停止按正式证据展示。</p>
          ) : null}
        </div>
      ) : null}

      {multiApproved ? (
        <div className="mt-3 space-y-6" data-testid="multi-document-answer-groups">
          {answer.multi_source_notice ? (
            <div className="border-l-2 border-warning-border bg-warning-bg px-3 py-2 text-sm leading-6 text-warning-fg">
              {answer.multi_source_notice}
            </div>
          ) : null}
          {(answer.document_groups || []).map((group) => (
            <section key={`${group.document_id || group.document_title}-${group.version_id || group.version_number}`} className="border-t border-faint pt-4 first:border-t-0 first:pt-0">
              <div className="mb-3 flex flex-wrap items-baseline gap-2">
                <h3 className="text-sm font-semibold text-foreground">{group.document_title || "未命名文档"}</h3>
                <span className="text-xs text-muted-foreground">版本 v{group.version_number || "-"}</span>
              </div>
              <div className="space-y-5">
                {group.knowledge_citations.map((citation, index) => (
                  <div key={citation.item_id || index}>
                    <div className="flex gap-2 text-[15px] leading-7">
                      <span className="shrink-0 font-semibold text-primary">{index + 1}.</span>
                      <p className="font-medium text-foreground">{citation.claim_text}</p>
                    </div>
                    {citation.source_refs.map((source, sourceIndex) => (
                      <SourceCard
                        key={source.source_key || sourceIndex}
                        sessionId={sessionId}
                        messageId={envelope.messageId}
                        kind="approved"
                        source={source}
                        allowFullSource={false}
                      />
                    ))}
                  </div>
                ))}
              </div>
            </section>
          ))}
        </div>
      ) : null}

      {gap ? (
        <div className="mt-3">
          <p className="text-sm leading-7 text-foreground">
            已审核知识中没有找到足以回答该问题的内容，但原文存在可能相关段落。以下内容仅用于定位，需审核后才能成为正式答案。
          </p>
          {answer.raw_block_matches.map((source, index) => (
            <SourceCard
              key={source.source_key || index}
              sessionId={sessionId}
              messageId={envelope.messageId}
              kind="raw"
              source={source}
            />
          ))}
        </div>
      ) : null}

      {!modern && !approved && !multiApproved && !gap ? (
        <div className="mt-3 border-l-2 border-border px-3 py-2 text-sm leading-7 text-muted-foreground">
          当前版本未检索到足够依据。这不代表文档一定没有相关内容；可换一种说法重试，或将本条标记为可能遗漏。
        </div>
      ) : null}

      {!modelGeneral
      && onRequestModelGeneral
      && (
        answer.answer_status === "not_found_in_document"
        || answer.answer_status === "not_found_in_selected_documents"
        || partialWithMissing
      ) ? (
        <div className="mt-4 border-t border-faint pt-3">
          <Button
            type="button"
            variant="outline"
            size="sm"
            disabled={modelGeneralSubmitting}
            onClick={onRequestModelGeneral}
          >
            {modelGeneralSubmitting ? <Loader2 className="mr-2 size-4 animate-spin" /> : null}
            {partialWithMissing
              ? "用模型补充未覆盖部分"
              : "使用模型通用知识补充"}
          </Button>
          <p className="mt-2 text-xs leading-5 text-muted-foreground">
            将新增一条独立回答，并明确标记为未经当前文献验证。
          </p>
        </div>
      ) : null}

      {feedbackEnabled && !modelGeneral ? <FeedbackBar sessionId={sessionId} envelope={envelope} feedbackCaseHrefBase={feedbackCaseHrefBase} /> : null}
    </div>
  );
}

"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  type CaseReviewArtifact,
  type CaseSkillRun,
  type DoctorReportItem,
  type FindingItem,
  type ReviewDetail,
  approveReview,
  cancelSkillRun,
  confirmReviewArtifact,
  downloadReviewArtifactMarkdown,
  downloadReviewReport,
  getReviewCaseSkillRuns,
  getReviewDetail,
  retryCaseSkillRun,
  retryReview,
  setReviewVisibility,
  updateReviewArtifact,
} from "@/lib/api";
import ArtifactJsonEditor from "@/components/review-detail/artifacts/ArtifactJsonEditor";
import ArtifactRenderer from "@/components/review-detail/artifacts/ArtifactRenderer";
import { useAuth } from "@/lib/auth-context";
import { PlatformContextSection } from "@/components/review-detail/PlatformContextSection";
import { CheckpointOutcomesPanel, type CheckpointOutcome, type OutcomeSummary } from "@/components/observation/CheckpointOutcomesPanel";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Collapsible, CollapsibleContent, CollapsibleTrigger } from "@/components/ui/collapsible";
import { Separator } from "@/components/ui/separator";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";
import { toast } from "sonner";
import {
  AlertCircle,
  AlertTriangle,
  BookText,
  CheckCircle2,
  ChevronDown,
  FileDown,
  FileText,
  Info,
  Lock,
  RotateCcw,
  Share2,
  Sparkles,
  XCircle,
} from "lucide-react";
import { cn } from "@/lib/utils";
import {
  getCancelSkillRunToastMessage,
  getReviewDetailStatusMeta,
  isCancellableSkillRunStatus,
} from "@/components/skill-run/skillRunStatus";
import { CaseProcessingInspector } from "@/components/case-processing/CaseProcessingInspector";
import { AnswerSourcesWithReviewPreview } from "@/components/knowledge-sources/AnswerSourcesWithReviewPreview";

const DocumentSourcePreviewDialog = dynamic(
  () =>
    import("@/components/review-detail/DocumentSourcePreviewDialog").then(
      (module) => module.DocumentSourcePreviewDialog,
    ),
  { ssr: false },
);

const KbEvidenceChunkPreviewDialog = dynamic(
  () =>
    import("@/components/review-detail/KbEvidenceChunkPreviewDialog").then(
      (module) => module.KbEvidenceChunkPreviewDialog,
    ),
  { ssr: false },
);

const ISSUE_TYPES = new Set(["issue", "unreasonable"]);
const isIssueFinding = (item: { finding_type: string }) => ISSUE_TYPES.has(item.finding_type);

const FINAL_OUTCOME_LABEL: Record<string, string> = {
  normal: "正常输出",
  insufficient_info: "信息不足",
  blocked: "阻断",
  issue: "存在问题",
  review_needed: "需复核",
  ok: "全部符合"
};

const CLINICAL_OUTCOME_LABEL: Record<string, string> = {
  blocked: "阻断",
  issue_present: "存在用药问题",
  needs_plan: "部分待核验",
  ok: "用药合理",
  insufficient: "信息不足",
};

const CLINICAL_OUTCOME_COLOR: Record<string, string> = {
  blocked: "warning",
  issue_present: "error",
  needs_plan: "gold",
  ok: "success",
  insufficient: "default",
};

const FINDING_TYPE_LABEL: Record<string, string> = {
  issue: "问题",
  needs_plan: "待核验",
  ok: "合理",
  insufficient: "信息不足",
  reasonable: "合理",
  unreasonable: "不合理",
  to_verify: "待核验",
  insufficient_info: "信息不足"
};

const INSUFFICIENT_CAUSE_LABEL: Record<string, string> = {
  chart_missing: "病历未记录",
  extractor_gap: "系统未提取",
  evidence_missing: "证据链不足",
  policy_blocked: "策略阻断",
  llm_inconsistent: "判定不一致",
  unclassified: "待分类",
};

const FINDING_RESULT_COLOR: Record<string, string> = {
  issue: "error",
  needs_plan: "warning",
  ok: "success",
  insufficient: "info",
  reasonable: "success",
  unreasonable: "error",
  to_verify: "warning",
  insufficient_info: "info"
};

const RETRYABLE_CASE_SKILL_RUN_STATUSES = new Set(["failed", "cancelled"]);
const AUTO_REFRESH_REVIEW_STATUSES = new Set(["queued", "enqueueing", "running", "cancel_requested"]);
const AUTO_REFRESH_CASE_SKILL_RUN_STATUSES = new Set(["pending", "running"]);
const LLM_RUNTIME_FAILURE_CODES = new Set([
  "llm_call_failed",
  "llm_provider_insufficient_balance",
  "llm_provider_invalid_response",
  "llm_provider_missing_choices",
  "llm_output_parse_failed",
]);

function formatFindingTypeLabel(value: string): string {
  return FINDING_TYPE_LABEL[value] ?? value ?? "-";
}

function compactFindingId(findingId: string): string {
  const raw = findingId || "";
  if (!raw) {
    return "-";
  }
  const parts = raw.split("::");
  return parts[parts.length - 1] || raw;
}

function compactCapabilityCode(value?: string | null): string {
  if (value === "chart_qc") return "QC";
  if (value === "pharma_analysis") return "PHA";
  if (value === "pharma_education") return "EDU";
  if (value === "legacy_case_review") return "LEG";
  const normalized = String(value || "").trim();
  if (!normalized) {
    return "";
  }
  return normalized
    .split(/[_\s-]+/)
    .filter(Boolean)
    .map((part) => part.slice(0, 1).toUpperCase())
    .join("")
    .slice(0, 4);
}

function compactFindingDisplayId(finding: FindingItem): string {
  const shortId = compactFindingId(finding.finding_id);
  const capabilityCode = compactCapabilityCode(finding.capability_type);
  return capabilityCode ? `${capabilityCode} · ${shortId}` : shortId;
}

function normalizeQuote(value: string): string {
  return (value || "").replace(/\s+/g, " ").trim();
}

function formatScore(value?: number | null): string {
  if (value === undefined || value === null || Number.isNaN(value)) {
    return "-";
  }
  return value.toFixed(2);
}

function formatDateTime(value?: string | null): string {
  if (!value) return "-";
  try {
    const d = new Date(value);
    if (Number.isNaN(d.getTime())) return value;
    return d.toLocaleString("zh-CN", { hour12: false });
  } catch {
    return value;
  }
}

function formatDuration(ms?: number | null): string {
  if (ms === undefined || ms === null) return "-";
  if (ms < 1000) return `${ms}ms`;
  const seconds = Math.floor(ms / 1000);
  if (seconds < 60) return `${seconds}秒`;
  const minutes = Math.floor(seconds / 60);
  const remainSeconds = seconds % 60;
  return `${minutes}分${remainSeconds}秒`;
}

function sourceScopeLabel(value?: string | null): string {
  const raw = String(value || "").toLowerCase();
  if (raw === "kb") {
    return "指南";
  }
  if (raw === "case") {
    return "文档";
  }
  if (raw === "table_cell") {
    return "表格单元格";
  }
  return "未标注";
}

function stableEvidenceSourceKind(
  evidence: FindingItem["evidence"][number],
): "kb" | "case" | "table_cell" | null {
  const raw = String(evidence.source_kind || evidence.source_scope || "").toLowerCase();
  if (raw === "kb" || raw === "kb_chunk" || raw === "kb_doc") {
    return "kb";
  }
  if (raw === "table_cell") {
    return "table_cell";
  }
  if (raw === "case" || raw === "chart" || raw === "chart_document" || raw === "chart_section") {
    return "case";
  }
  return null;
}

function isInternalSeedPpiEvidence(evidence: FindingItem["evidence"][number]): boolean {
  const needle = "seed-ppi-prescription-review-reference-kb";
  return [evidence.source_id, evidence.source_chunk_id, evidence.paragraph_id, evidence.evidence_id]
    .some((value) => String(value || "").includes(needle));
}

function evidenceSourceBadgeVariant(
  sourceKind: "kb" | "case" | "table_cell" | null,
): "info" | "success" | "secondary" {
  if (sourceKind === "kb") {
    return "info";
  }
  if (sourceKind === "case" || sourceKind === "table_cell") {
    return "success";
  }
  return "secondary";
}

function evidenceActionCopy(
  evidence: FindingItem["evidence"][number],
): { label: string; helper: string; disabled: boolean } {
  const sourceKind = stableEvidenceSourceKind(evidence);
  const internalSeedPpiEvidence = isInternalSeedPpiEvidence(evidence);
  const canOpenKbChunk = sourceKind === "kb" && !internalSeedPpiEvidence && !!evidence.source_id && !!evidence.source_chunk_id;
  const canOpenKbSource = sourceKind === "kb" && !internalSeedPpiEvidence && !!evidence.source_id;
  const canOpenCaseSource = sourceKind === "case" && !!evidence.source_id;
  const canOpenTableCell = sourceKind === "table_cell" && !!evidence.source_id;

  if (canOpenKbChunk) {
    return {
      label: "查看证据片段",
      helper: evidence.page_no ? `可继续查看原始 PDF，第 ${evidence.page_no} 页起。` : "可继续查看原始 PDF。",
      disabled: false,
    };
  }

  if (canOpenKbSource) {
    return {
      label: "打开原始 PDF",
      helper: evidence.page_no
        ? `历史记录未保留稳定片段定位，将直接打开原始 PDF，第 ${evidence.page_no} 页起。`
        : "历史记录未保留稳定片段定位，将直接打开原始 PDF。",
      disabled: false,
    };
  }

  if (canOpenCaseSource) {
    return {
      label: evidence.page_no ? "打开原文" : "从第 1 页打开",
      helper: evidence.page_no ? `默认跳到第 ${evidence.page_no} 页。` : "缺少稳定页码，将从第 1 页开始。",
      disabled: false,
    };
  }
  if (canOpenTableCell) {
    return {
      label: "查看单元格",
      helper: "可查看表格单元格及附近行列。",
      disabled: false,
    };
  }

  return {
    label: "暂不可预览",
    helper: internalSeedPpiEvidence ? "这是系统内置 PPI 规则依据占位，不是用户上传文件。" : "历史记录未保留可预览定位信息。",
    disabled: true,
  };
}

function findingVerdictText(
  findingType: string,
  medicationName?: string | null,
  conclusionText?: string | null
): string {
  if (conclusionText && conclusionText.trim()) {
    return conclusionText.trim();
  }
  const med = (medicationName || "该检查点").trim();
  if (findingType === "ok" || findingType === "reasonable") {
    return `${med}：判定为合理。`;
  }
  if (findingType === "issue" || findingType === "unreasonable") {
    return `${med}：判定为不合理。`;
  }
  if (findingType === "needs_plan" || findingType === "to_verify") {
    return `${med}：证据尚不足，暂列待核验。`;
  }
  return `${med}：信息不足，暂无法完成有效分析。`;
}

type TriggerConditionItem = {
  label: string;
  value: string;
};

const TRIGGER_KEY_LABELS: Record<string, string> = {
  rule_id: "规则ID",
  rule_type: "规则类型",
  title: "检查点",
  dedupe_key: "去重键",
  target_medications: "目标药物",
  target_medication_text: "药物文本",
  facts_id: "事实ID",
  evidence_spans: "证据段落",
  skill_rule: "规则ID",
  check: "检查器",
  条件: "条件",
  检查点: "检查点",
  规则动作: "规则动作",
  命中词: "命中词",
  诊断摘要: "诊断摘要",
  用药概览: "用药概览",
  病程摘要: "病程摘要",
  文档覆盖: "文档覆盖",
  关联用药: "关联用药",
  病历用药: "文档用药",
  主诉: "主诉"
};

function formatTriggerConditions(rawConditions?: Record<string, unknown> | Array<string | Record<string, unknown>> | null): TriggerConditionItem[] {
  if (!rawConditions) {
    return [{ label: "条件", value: "-" }];
  }

  // New structured dict format
  if (rawConditions && !Array.isArray(rawConditions) && typeof rawConditions === "object") {
    const output: TriggerConditionItem[] = [];
    for (const [key, val] of Object.entries(rawConditions)) {
      if (val == null || val === "") continue;
      const label = TRIGGER_KEY_LABELS[key] || key;
      let value: string;
      if (Array.isArray(val)) {
        value = val.length ? val.join("、") : "-";
      } else if (typeof val === "object") {
        value = JSON.stringify(val);
      } else {
        value = String(val);
      }
      output.push({ label, value });
    }
    return output.length ? output : [{ label: "条件", value: "-" }];
  }

  // Array format — could be list[dict] (reasoning_units) or list[str] (legacy)
  const items = Array.isArray(rawConditions) ? rawConditions : [];
  if (!items.length) {
    return [{ label: "条件", value: "-" }];
  }

  // list[dict] from reasoning_units: [{checkpoint_id, check, severity}]
  if (typeof items[0] === "object" && items[0] !== null && !Array.isArray(items[0])) {
    const output: TriggerConditionItem[] = [];
    for (const item of items) {
      const obj = item as Record<string, unknown>;
      const cpId = String(obj.checkpoint_id || "");
      const check = String(obj.check || "");
      const severity = String(obj.severity || "");
      if (!cpId) continue;
      const value = check
        ? `${cpId}: ${check}${severity ? ` [${severity}]` : ""}`
        : cpId;
      output.push({ label: "检查点", value });
    }
    return output.length ? output : [{ label: "条件", value: "-" }];
  }

  // Legacy string array format
  const output: TriggerConditionItem[] = [];
  const seen = new Set<string>();
  for (const raw of items) {
    const text = String(raw || "").trim();
    if (!text) continue;
    const matched = text.match(/^([^=：:]{1,24})[=：:]\s*(.+)$/);
    if (matched) {
      const label = TRIGGER_KEY_LABELS[matched[1].trim()] || matched[1].trim();
      const value = matched[2].trim() || "-";
      const dedupe = `${label}::${value}`;
      if (!seen.has(dedupe)) { seen.add(dedupe); output.push({ label, value }); }
    } else {
      const dedupe = `条件::${text}`;
      if (!seen.has(dedupe)) { seen.add(dedupe); output.push({ label: "条件", value: text }); }
    }
  }
  return output.length ? output : [{ label: "条件", value: "-" }];
}

function formatReasoningBlocks(raw: string | null | undefined): string[] {
  const text = String(raw || "")
    .replace(/\r\n/g, "\n")
    .replace(/[ \t]+/g, " ")
    .trim();
  if (!text) {
    return ["-"];
  }

  const byLines = text
    .split(/\n+/)
    .map((item) => item.trim())
    .filter(Boolean);
  if (byLines.length > 1) {
    return byLines;
  }

  const normalizedWithMarkers = text
    .replace(/\s*(结论：)/g, "\n$1")
    .replace(/\s*(人话解释：)/g, "\n$1")
    .replace(/\s*(判定依据：)/g, "\n$1")
    .replace(/\s*(病历具体情况：)/g, "\n$1")
    .replace(/\s*(病历用药方案：)/g, "\n$1")
    .replace(/\s*(指南具体条款：)/g, "\n$1")
    .replace(/\s*(冲突点：)/g, "\n$1")
    .replace(/\s*(一致点：)/g, "\n$1")
    .replace(/\s*(核验点：)/g, "\n$1")
    .replace(/\s*(病历证据：)/g, "\n$1")
    .replace(/\s*(指南证据：)/g, "\n$1")
    .trim();

  const chunks = normalizedWithMarkers
    .split(/\n+/)
    .map((item) => item.trim())
    .filter(Boolean);
  if (chunks.length > 1) {
    return chunks;
  }

  const sentenceChunks = normalizedWithMarkers
    .replace(/([。！？；;])(?=[^\s])/g, "$1\n")
    .split(/\n+/)
    .map((item) => item.trim())
    .filter(Boolean);
  return sentenceChunks.length ? sentenceChunks : [text];
}

/** Map antd-style color tokens to semantic Badge variant */
function statusBadgeVariant(color: string): "default" | "secondary" | "destructive" | "success" | "warning" | "danger" | "info" {
  switch (color) {
    case "success":
    case "green":
      return "success";
    case "error":
      return "danger";
    case "warning":
    case "gold":
      return "warning";
    case "processing":
    case "blue":
      return "info";
    case "purple":
      return "secondary";
    default:
      return "secondary";
  }
}

/** Map finding result color tokens to Alert styling */
function findingAlertProps(colorToken: string): { variant?: "destructive"; className?: string; icon: React.ReactNode } {
  switch (colorToken) {
    case "error":
      return { variant: "destructive", icon: <AlertCircle className="h-4 w-4" /> };
    case "warning":
      return { className: "border-warning-border bg-warning-bg text-warning-fg", icon: <AlertTriangle className="h-4 w-4" /> };
    case "success":
      return { className: "border-success-border bg-success-bg text-success-fg", icon: <CheckCircle2 className="h-4 w-4" /> };
    case "info":
    default:
      return { className: "border-info-border bg-info-bg text-info-fg", icon: <Info className="h-4 w-4" /> };
  }
}

function riskLevelBadgeVariant(value?: string | null): "secondary" | "warning" | "danger" | "success" {
  if (value === "high") {
    return "danger";
  }
  if (value === "medium") {
    return "warning";
  }
  return "success";
}

function riskLevelLabel(value?: string | null): string {
  if (value === "high") return "高风险";
  if (value === "medium") return "中风险";
  if (value === "low") return "低风险";
  return value || "未标注";
}

function SummaryMetric({
  label,
  value,
  helper,
}: {
  label: string;
  value: string;
  helper?: string;
}) {
  return (
    <div className="rounded-lg border border-faint bg-card px-4 py-3">
      <div className="text-badge text-muted-foreground">{label}</div>
      <div className="mt-1 text-sm font-medium text-foreground">{value}</div>
      {helper ? <div className="mt-1 text-badge text-muted-foreground">{helper}</div> : null}
    </div>
  );
}

function MetaGrid({ items }: { items: Array<{ label: string; value: string }> }) {
  return (
    <div className="grid gap-3 sm:grid-cols-2">
      {items.map((item) => (
        <div
          key={item.label}
          className="rounded-lg border border-faint bg-secondary px-4 py-3"
        >
          <div className="text-badge text-muted-foreground">{item.label}</div>
          <div className="mt-1 text-sm leading-6 text-foreground">{item.value}</div>
        </div>
      ))}
    </div>
  );
}

function objectRecord(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function recordArray(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value)
    ? value.filter((item): item is Record<string, unknown> => (
        typeof item === "object" && item !== null && !Array.isArray(item)
      ))
    : [];
}

function getLlmRuntimeFailure(detail?: ReviewDetail | null): { code: string; message: string } | null {
  if (!detail) return null;
  if (detail.llm_runtime_failure === true) {
    return {
      code: "llm_call_failed",
      message: "模型调用失败，未完成内涵质控。",
    };
  }
  const candidates = [
    ...recordArray(detail.warnings),
    ...recordArray(objectRecord(detail.trace).runtime_diagnostics),
  ];
  for (const item of candidates) {
    const code = String(item.code || "");
    if (LLM_RUNTIME_FAILURE_CODES.has(code)) {
      return {
        code,
        message: String(item.message || "模型调用失败，未完成内涵质控。"),
      };
    }
  }

  const llmEvents = recordArray(objectRecord(detail.trace).llm_events);
  for (const event of llmEvents) {
    const code = String(event.error_code || "");
    const validationError = String(event.validation_error || "");
    if (
      LLM_RUNTIME_FAILURE_CODES.has(code)
      || (!code && /NoneType|insufficient balance|llm_provider/i.test(validationError))
    ) {
      return {
        code: code || "llm_call_failed",
        message: "模型调用失败，未完成内涵质控。",
      };
    }
  }
  return null;
}

function tableText(row: Record<string, unknown>, key: string): string {
  const value = row[key];
  if (value === null || value === undefined) {
    return "-";
  }
  const text = String(value).trim();
  return text || "-";
}

function rowIssueDetails(row: Record<string, unknown>): string[] {
  const raw = row.issue_details;
  if (Array.isArray(raw)) {
    const items = raw.map((item) => String(item || "").trim()).filter(Boolean);
    if (items.length > 0) {
      return items;
    }
  }
  const fallback = tableText(row, "issue_summary");
  return fallback === "-" ? [] : fallback.split("；").map((item) => item.trim()).filter(Boolean);
}

function metricText(value: unknown): string {
  if (value === null || value === undefined || value === "") {
    return "-";
  }
  return String(value);
}

function TableBatchRowsTable({
  rows,
  issueOnly,
}: {
  rows: Array<Record<string, unknown>>;
  issueOnly?: boolean;
}) {
  if (rows.length === 0) {
    return (
      <div className="rounded-lg border border-dashed border-faint bg-secondary px-6 py-8 text-center text-sm text-muted-foreground">
        无记录
      </div>
    );
  }

  return (
    <div className="space-y-3">
      {rows.map((row, index) => {
        const status = issueOnly ? "规则命中，需药师复核" : tableText(row, "screening_status");
        const isHit = status.includes("规则命中");
        const issueDetails = rowIssueDetails(row);
        const serialNo = tableText(row, "serial_no");
        const prescriptionNo = tableText(row, "prescription_no");
        const patientId = tableText(row, "patient_id");
        const department = tableText(row, "department");
        const diagnoses = tableText(row, "diagnoses");
        const ppiMedications = tableText(row, "ppi_medications");

        return (
          <article
            key={`${serialNo}::${prescriptionNo}::${index}`}
            className={cn(
              "rounded-lg border bg-card px-4 py-4 shadow-sm",
              isHit ? "border-warning-border" : "border-faint",
            )}
          >
            <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <span className="rounded-md bg-secondary px-2.5 py-1 text-xs font-semibold text-foreground">
                  序号 {serialNo}
                </span>
                <span className="rounded-md border border-faint px-2.5 py-1 text-xs text-muted-foreground">
                  处方号 {prescriptionNo}
                </span>
                <span className="rounded-md border border-faint px-2.5 py-1 text-xs text-muted-foreground">
                  患者ID {patientId}
                </span>
                <span className="rounded-md border border-faint px-2.5 py-1 text-xs text-muted-foreground">
                  科室 {department}
                </span>
              </div>
              <Badge variant={isHit ? "warning" : "success"} className="w-fit shrink-0">
                {status}
              </Badge>
            </div>

            <div className="mt-4 grid gap-3 xl:grid-cols-[minmax(0,1fr)_minmax(0,1.08fr)]">
              <div className="rounded-md bg-secondary px-3 py-3">
                <div className="text-badge text-muted-foreground">诊断</div>
                <div className="mt-1 whitespace-pre-wrap break-words text-sm leading-6 text-foreground">
                  {diagnoses}
                </div>
              </div>
              <div className="rounded-md bg-secondary px-3 py-3">
                <div className="text-badge text-muted-foreground">PPI药品及用法用量</div>
                <div className="mt-1 whitespace-pre-wrap break-words text-sm leading-6 text-foreground">
                  {ppiMedications}
                </div>
              </div>
            </div>

            <div
              className={cn(
                "mt-3 rounded-md border px-3 py-3",
                isHit
                  ? "border-warning-border bg-warning-bg"
                  : "border-faint bg-secondary/70",
              )}
            >
              <div className="text-badge font-medium text-foreground">
                {isHit ? "具体复核点" : "筛查结果"}
              </div>
              {issueDetails.length > 0 ? (
                <ul className="mt-2 list-disc space-y-1.5 pl-5 text-sm leading-6 text-foreground">
                  {issueDetails.map((item, itemIndex) => (
                    <li key={`${itemIndex}-${item}`} className="break-words">
                      {item}
                    </li>
                  ))}
                </ul>
              ) : (
                <p className="mt-2 text-sm leading-6 text-muted-foreground">未命中需复核规则。</p>
              )}
            </div>
          </article>
        );
      })}
    </div>
  );
}

function TableBatchBusinessReport({ report }: { report: Record<string, unknown> }) {
  const humanViews = objectRecord(report.human_facing_views);
  const summary = objectRecord(humanViews.business_summary);
  const screeningRows = recordArray(humanViews.prescription_screening_table);
  const hitRows = recordArray(humanViews.rule_hit_detail_table);
  const reasonRows = recordArray(humanViews.reason_analysis);
  const managementActions = Array.isArray(humanViews.management_actions)
    ? humanViews.management_actions.map((item) => String(item || "").trim()).filter(Boolean)
    : [];

  if (
    Object.keys(summary).length === 0 &&
    screeningRows.length === 0 &&
    hitRows.length === 0 &&
    reasonRows.length === 0 &&
    managementActions.length === 0
  ) {
    return null;
  }

  return (
    <Card className="gap-0" data-testid="table-batch-business-report">
      <CardHeader className="border-b border-faint">
        <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
          <div className="space-y-2">
            <CardTitle className="text-base">PPI 表格处方点评报告</CardTitle>
            <CardDescription>
              逐处方展示 deterministic 规则筛查结果；规则命中表示需要药师复核，不代表最终临床结论。
            </CardDescription>
          </div>
          <Badge variant="outline">table_batch_report_v2</Badge>
        </div>
      </CardHeader>
      <CardContent className="space-y-6 px-6 py-5">
        <div className="grid gap-3 sm:grid-cols-2 xl:grid-cols-5">
          <SummaryMetric label="审核患者数" value={metricText(summary.reviewed_patient_count)} />
          <SummaryMetric label="审核处方数" value={metricText(summary.reviewed_prescription_count)} />
          <SummaryMetric label="命中患者数" value={metricText(summary.rule_hit_patient_count)} />
          <SummaryMetric label="命中处方数" value={metricText(summary.rule_hit_prescription_count)} />
          <SummaryMetric
            label="命中率"
            value={summary.rule_hit_rate_percent == null ? "-" : `${metricText(summary.rule_hit_rate_percent)}%`}
          />
        </div>

        <Alert className="border-info-border bg-info-bg text-info-fg">
          <Info className="h-4 w-4" />
          <AlertTitle>阅读口径</AlertTitle>
          <AlertDescription>
            “处方筛查明细表”保留全部处方；“规则命中处方明细表”只列需要药师复核的处方，便于优先处理。
          </AlertDescription>
        </Alert>

        <section className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-semibold text-foreground">处方筛查明细表</h3>
              <p className="mt-1 text-xs text-muted-foreground">全部处方逐条展示，包含未命中与命中规则的记录。</p>
            </div>
            <Badge variant="secondary">{screeningRows.length} 行</Badge>
          </div>
          <TableBatchRowsTable rows={screeningRows} />
        </section>

        <section className="space-y-3">
          <div className="flex flex-wrap items-center justify-between gap-3">
            <div>
              <h3 className="text-sm font-semibold text-foreground">规则命中处方明细表</h3>
              <p className="mt-1 text-xs text-muted-foreground">仅展示命中规则、需要药师复核的处方。</p>
            </div>
            <Badge variant="warning">{hitRows.length} 行</Badge>
          </div>
          <TableBatchRowsTable rows={hitRows} issueOnly />
        </section>

        {reasonRows.length > 0 ? (
          <section className="space-y-3">
            <h3 className="text-sm font-semibold text-foreground">主要命中原因分析</h3>
            <div className="overflow-x-auto rounded-lg border border-faint">
              <Table className="min-w-[760px]">
                <TableHeader>
                  <TableRow>
                    <TableHead>点评维度</TableHead>
                    <TableHead>命中患者数</TableHead>
                    <TableHead>命中项数</TableHead>
                    <TableHead>复核要点</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {reasonRows.map((row, index) => (
                    <TableRow key={`${tableText(row, "rule_group")}::${index}`}>
                      <TableCell className="font-medium">{tableText(row, "dimension")}</TableCell>
                      <TableCell>{tableText(row, "patient_count")}</TableCell>
                      <TableCell>{tableText(row, "finding_count")}</TableCell>
                      <TableCell className="text-muted-foreground">{tableText(row, "review_point")}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            </div>
          </section>
        ) : null}

        {managementActions.length > 0 ? (
          <section className="space-y-3">
            <h3 className="text-sm font-semibold text-foreground">药师复核与管理动作</h3>
            <div className="rounded-lg border border-faint bg-secondary px-4 py-4">
              <ol className="space-y-2 text-sm leading-6 text-muted-foreground">
                {managementActions.map((item, index) => (
                  <li key={`${item}::${index}`} className="flex gap-2">
                    <span className="text-foreground">{index + 1}.</span>
                    <span>{item}</span>
                  </li>
                ))}
              </ol>
            </div>
          </section>
        ) : null}
      </CardContent>
    </Card>
  );
}

function caseSkillStatusMeta(status: string): {
  label: string;
  variant: "secondary" | "info" | "success" | "danger" | "warning";
} {
  switch (status) {
    case "pending":
      return { label: "等待中", variant: "secondary" };
    case "running":
      return { label: "运行中", variant: "info" };
    case "succeeded":
      return { label: "成功", variant: "success" };
    case "failed":
      return { label: "失败", variant: "danger" };
    case "cancelled":
      return { label: "已取消", variant: "warning" };
    default:
      return { label: status || "未知", variant: "secondary" };
  }
}

function capabilityLabel(value?: string | null): string {
  if (value === "chart_qc") return "病历质控";
  if (value === "pharma_analysis") return "用药分析";
  if (value === "pharma_education") return "用药教育";
  if (value === "legacy_case_review") return "历史点评";
  return value || "未标注";
}

function CaseSkillRunPanel({
  runs,
  error,
  includeSuperseded,
  onToggleHistory,
  retryingRunId,
  onRetryRun,
}: {
  runs: CaseSkillRun[];
  error?: string | null;
  includeSuperseded: boolean;
  onToggleHistory: () => void;
  retryingRunId?: string | null;
  onRetryRun?: (run: CaseSkillRun) => void;
}) {
  return (
    <Card className="gap-0">
      <CardHeader className="border-b border-faint">
        <div className="flex items-start justify-between gap-3">
          <div>
            <CardTitle>技能运行</CardTitle>
            <CardDescription>按 skill 展示当前 attempt、状态和错误信息。</CardDescription>
          </div>
          <Button variant="outline" size="sm" onClick={onToggleHistory}>
            {includeSuperseded ? "仅看当前" : "历史 attempt"}
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-3 px-6 py-4">
        {error ? (
          <Alert className="border-warning-border bg-warning-bg text-warning-fg">
            <AlertTriangle className="h-4 w-4" />
            <AlertTitle>技能运行状态暂不可用</AlertTitle>
            <AlertDescription>{error}</AlertDescription>
          </Alert>
        ) : null}

        {!error && runs.length === 0 ? (
          <div className="rounded-lg border border-dashed border-faint bg-secondary px-4 py-6 text-center text-sm text-muted-foreground">
            暂无技能运行记录
          </div>
        ) : null}

        {runs.map((run) => {
          const meta = caseSkillStatusMeta(run.status);
          return (
            <div
              key={run.case_skill_run_id}
              className="rounded-lg border border-faint bg-card px-4 py-3"
            >
              <div className="flex items-start justify-between gap-3">
                <div className="min-w-0 space-y-1">
                  <div className="truncate text-sm font-medium text-foreground">
                    {run.skill_id || "未命名 skill"}
                  </div>
                  <div className="text-badge text-muted-foreground">
                    {capabilityLabel(run.capability_type)} · {run.version_label || run.skill_version_id || "未标注版本"} · 顺序 {run.sequence_no} · 第 {run.attempt_no} 次
                  </div>
                  {!run.is_active ? (
                    <div className="text-badge text-muted-foreground">历史 attempt，当前报告默认不展示其 findings / artifact。</div>
                  ) : null}
                </div>
                <Badge variant={meta.variant}>{meta.label}</Badge>
              </div>

              <div className="mt-3 grid gap-2 text-xs text-muted-foreground">
                <div className="flex justify-between gap-3">
                  <span>开始</span>
                  <span className="text-right">{formatDateTime(run.started_at)}</span>
                </div>
                <div className="flex justify-between gap-3">
                  <span>结束</span>
                  <span className="text-right">{formatDateTime(run.completed_at)}</span>
                </div>
                <div className="flex justify-between gap-3">
                  <span>Catalog</span>
                  <span className="max-w-[180px] truncate text-right">{run.catalog_hash || "-"}</span>
                </div>
                <div className="flex justify-between gap-3">
                  <span>执行路径</span>
                  <span className="text-right">
                    {run.execution_path === "v2_declarative" ? "V2 declarative" : "V1"}
                  </span>
                </div>
              </div>

              {run.error_text ? (
                <div className="mt-3 rounded-md border border-danger-border bg-danger-bg px-3 py-2 text-xs leading-5 text-destructive">
                  {run.error_text}
                </div>
              ) : null}

              {run.is_active && RETRYABLE_CASE_SKILL_RUN_STATUSES.has(run.status) && onRetryRun ? (
                <div className="mt-3 flex justify-end">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => onRetryRun(run)}
                    disabled={retryingRunId === run.case_skill_run_id}
                  >
                    <RotateCcw className="size-4" />
                    {retryingRunId === run.case_skill_run_id ? "重跑中" : "重跑此 skill"}
                  </Button>
                </div>
              ) : null}
            </div>
          );
        })}
      </CardContent>
    </Card>
  );
}

function EvidenceTableBlock({
  runId,
  evidence,
}: {
  runId: string;
  evidence: FindingItem["evidence"];
}) {
  const [selectedKbEvidence, setSelectedKbEvidence] = useState<{
    evidenceId: string;
    docTitle?: string | null;
  } | null>(null);
  const [selectedSourcePreview, setSelectedSourcePreview] = useState<{
    sourceKind: "kb" | "case" | "table_cell";
    sourceId: string;
    initialPage?: number | null;
    docTitle?: string | null;
  } | null>(null);

  return (
    <>
      <div className="space-y-3 md:hidden">
        {evidence.length === 0 ? (
          <div className="rounded-lg border border-dashed border-faint bg-secondary/30 px-4 py-6 text-center text-sm text-muted-foreground">
            无证据
          </div>
        ) : (
          evidence.map((ev) => {
            const sourceKind = stableEvidenceSourceKind(ev);
            const internalSeedPpiEvidence = isInternalSeedPpiEvidence(ev);
            const canOpenKbChunk = sourceKind === "kb" && !internalSeedPpiEvidence && !!ev.source_id && !!ev.source_chunk_id;
            const canOpenSourcePreview = !internalSeedPpiEvidence && !!ev.source_id && (sourceKind === "kb" || sourceKind === "case" || sourceKind === "table_cell");
            const action = evidenceActionCopy(ev);

            return (
              <div key={ev.evidence_id} className="rounded-lg border border-faint bg-card px-4 py-4">
                <div className="flex items-start justify-between gap-3">
                  <div className="space-y-2">
                    <Badge variant={evidenceSourceBadgeVariant(sourceKind)}>
                      {sourceScopeLabel(sourceKind ?? ev.source_scope)}
                    </Badge>
                    <div className="text-sm font-medium text-foreground">{ev.doc_title || "未命名文档"}</div>
                  </div>
                  <div className="text-right text-badge text-muted-foreground">
                    <div>{ev.doc_version ? `版本 ${ev.doc_version}` : "未标版本"}</div>
                    <div>{ev.page_no ? `第 ${ev.page_no} 页` : "页码缺失"}</div>
                  </div>
                </div>

                <div className="mt-3 flex flex-wrap gap-2">
                  <Badge variant="outline">段落 {ev.paragraph_id || "-"}</Badge>
                  <Badge variant="outline">分数 {formatScore(ev.retrieval_score)}</Badge>
                </div>

                <div className="mt-3 rounded-lg border border-faint bg-secondary/20 px-3 py-3 text-sm leading-6 text-muted-foreground">
                  {normalizeQuote(ev.quote_text) || "-"}
                </div>

                <div className="mt-3 space-y-2">
                  {canOpenKbChunk ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="w-full justify-center"
                      data-testid={`review-evidence-action-${ev.evidence_id}`}
                      onClick={() => setSelectedKbEvidence({ evidenceId: ev.evidence_id, docTitle: ev.doc_title })}
                    >
                      <BookText className="mr-2 size-4" />
                      {action.label}
                    </Button>
                  ) : null}

                  {!canOpenKbChunk && canOpenSourcePreview ? (
                    <Button
                      type="button"
                      variant="outline"
                      size="sm"
                      className="w-full justify-center"
                      data-testid={`review-evidence-action-${ev.evidence_id}`}
                      onClick={() => setSelectedSourcePreview({
                        sourceKind: sourceKind || "case",
                        sourceId: ev.source_id || "",
                        initialPage: ev.page_no ?? null,
                        docTitle: ev.doc_title,
                      })}
                    >
                      <FileText className="mr-2 size-4" />
                      {action.label}
                    </Button>
                  ) : null}

                  {action.disabled ? (
                    <div
                      data-testid={`review-evidence-action-disabled-${ev.evidence_id}`}
                      className="rounded-md border border-dashed border-faint bg-secondary/30 px-3 py-2 text-xs leading-5 text-muted-foreground"
                    >
                      {action.helper}
                    </div>
                  ) : (
                    <div className="text-xs leading-5 text-muted-foreground">{action.helper}</div>
                  )}
                </div>
              </div>
            );
          })
        )}
      </div>

      <div className="hidden overflow-x-auto rounded-lg border border-faint md:block">
        <Table className="text-xs">
          <TableHeader>
            <TableRow>
              <TableHead className="w-[90px]">来源</TableHead>
              <TableHead className="w-[200px]">文档</TableHead>
              <TableHead className="w-[120px]">版本</TableHead>
              <TableHead className="w-[80px]">页码</TableHead>
              <TableHead className="w-[100px]">段落</TableHead>
              <TableHead>引用</TableHead>
              <TableHead className="w-[100px]">分数</TableHead>
              <TableHead className="w-[220px]">操作</TableHead>
            </TableRow>
          </TableHeader>
          <TableBody>
            {evidence.length === 0 ? (
              <TableRow>
                <TableCell colSpan={8} className="text-center text-muted-foreground">
                  无证据
                </TableCell>
              </TableRow>
            ) : (
              evidence.map((ev) => {
                const sourceKind = stableEvidenceSourceKind(ev);
                const internalSeedPpiEvidence = isInternalSeedPpiEvidence(ev);
                const canOpenKbChunk = sourceKind === "kb" && !internalSeedPpiEvidence && !!ev.source_id && !!ev.source_chunk_id;
                const canOpenSourcePreview = !internalSeedPpiEvidence && !!ev.source_id && (sourceKind === "kb" || sourceKind === "case" || sourceKind === "table_cell");
                const action = evidenceActionCopy(ev);

                return (
                  <TableRow key={ev.evidence_id}>
                    <TableCell>
                      <Badge variant={evidenceSourceBadgeVariant(sourceKind)}>
                        {sourceScopeLabel(sourceKind ?? ev.source_scope)}
                      </Badge>
                    </TableCell>
                    <TableCell>
                      <div className="space-y-1">
                        <div className="font-medium text-foreground">{ev.doc_title || "-"}</div>
                        {ev.source_id && !internalSeedPpiEvidence ? (
                          <div className="text-badge text-muted-foreground">ID: {ev.source_id}</div>
                        ) : null}
                      </div>
                    </TableCell>
                    <TableCell>{ev.doc_version || "-"}</TableCell>
                    <TableCell>{ev.page_no ?? "-"}</TableCell>
                    <TableCell>{ev.paragraph_id || "-"}</TableCell>
                    <TableCell>
                      <span className="block max-w-[460px] whitespace-pre-wrap break-words leading-5">
                        {normalizeQuote(ev.quote_text) || "-"}
                      </span>
                    </TableCell>
                    <TableCell>{formatScore(ev.retrieval_score)}</TableCell>
                    <TableCell>
                      <div className="space-y-2">
                        {canOpenKbChunk ? (
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="w-full justify-center"
                            data-testid={`review-evidence-action-${ev.evidence_id}`}
                            onClick={() => setSelectedKbEvidence({ evidenceId: ev.evidence_id, docTitle: ev.doc_title })}
                          >
                            <BookText className="mr-2 size-4" />
                            {action.label}
                          </Button>
                        ) : null}
                        {!canOpenKbChunk && canOpenSourcePreview ? (
                          <Button
                            type="button"
                            variant="outline"
                            size="sm"
                            className="w-full justify-center"
                            data-testid={`review-evidence-action-${ev.evidence_id}`}
                            onClick={() => setSelectedSourcePreview({
                              sourceKind: sourceKind || "case",
                              sourceId: ev.source_id || "",
                              initialPage: ev.page_no ?? null,
                              docTitle: ev.doc_title,
                            })}
                          >
                            <FileText className="mr-2 size-4" />
                            {action.label}
                          </Button>
                        ) : null}
                        <div className="text-badge leading-5 text-muted-foreground">
                          {action.helper}
                        </div>
                      </div>
                    </TableCell>
                  </TableRow>
                );
              })
            )}
          </TableBody>
        </Table>
      </div>

      <KbEvidenceChunkPreviewDialog
        open={selectedKbEvidence !== null}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) {
            setSelectedKbEvidence(null);
          }
        }}
        runId={runId}
        evidenceId={selectedKbEvidence?.evidenceId ?? null}
        docTitle={selectedKbEvidence?.docTitle}
      />

      <DocumentSourcePreviewDialog
        open={selectedSourcePreview !== null}
        onOpenChange={(nextOpen) => {
          if (!nextOpen) {
            setSelectedSourcePreview(null);
          }
        }}
        runId={runId}
        sourceKind={selectedSourcePreview?.sourceKind ?? null}
        sourceId={selectedSourcePreview?.sourceId ?? null}
        initialPage={selectedSourcePreview?.initialPage ?? null}
        docTitle={selectedSourcePreview?.docTitle}
      />
    </>
  );
}

function DetailBulletList({
  title,
  items,
}: {
  title: string;
  items: string[];
}) {
  return (
    <div className="rounded-lg border border-faint bg-card px-4 py-3">
      <div className="text-sm font-medium text-foreground">{title}</div>
      <div className="mt-2 space-y-2 text-sm leading-6 text-muted-foreground">
        {items.length > 0 ? (
          items.map((item, index) => <div key={`${title}-${index}`}>{item}</div>)
        ) : (
          <div>-</div>
        )}
      </div>
    </div>
  );
}

function DoctorReportIssueCard({
  item,
  index,
}: {
  item: DoctorReportItem;
  index: number;
}) {
  const [open, setOpen] = useState(false);
  const summary = item.plain_reason || item.reason || "-";

  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <div className="overflow-hidden rounded-lg border border-faint bg-card">
        <CollapsibleTrigger
          className="w-full"
          aria-label={`${open ? "收起" : "展开"}问题项 ${index + 1}${item.problem ? `：${item.problem}` : ""}`}
        >
          <div className="flex flex-col gap-3 px-4 py-4 text-left transition-colors hover:bg-secondary sm:flex-row sm:items-start sm:justify-between">
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={statusBadgeVariant(FINDING_RESULT_COLOR[item.finding_type] ?? "warning")}>
                  {formatFindingTypeLabel(item.finding_type)}
                </Badge>
                <Badge variant={riskLevelBadgeVariant(item.risk_level)}>
                  {riskLevelLabel(item.risk_level)}
                </Badge>
              </div>
              <div className="text-sm font-semibold text-foreground">
                {index + 1}. {item.problem || "-"}
              </div>
              <p className="line-clamp-2 text-sm leading-6 text-muted-foreground">
                {summary}
              </p>
            </div>
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <span>{open ? "收起详情" : "展开详情"}</span>
              <ChevronDown className={cn("size-4 transition-transform", open && "rotate-180")} />
            </div>
          </div>
        </CollapsibleTrigger>
        <CollapsibleContent>
          <Separator />
          <div className="space-y-4 px-4 py-4">
            <div className="grid gap-4 lg:grid-cols-2">
              <DetailBulletList
                title="结论与依据"
                items={[
                  `结论：${formatFindingTypeLabel(item.finding_type)}`,
                  `人话解释：${item.plain_reason || item.reason || "-"}`,
                  ...(item.plain_reason && item.reason && item.plain_reason !== item.reason ? [`详细依据：${item.reason}`] : []),
                ]}
              />
              <DetailBulletList
                title="处理建议"
                items={[
                  `建议：${item.recommendation || "-"}`,
                  `风险等级：${riskLevelLabel(item.risk_level)}`,
                ]}
              />
            </div>

            <div className="grid gap-4 lg:grid-cols-2">
              <DetailBulletList
                title="病例信息"
                items={[
                  `文档具体情况：${item.case_condition || "-"}`,
                  `文档用药方案：${item.regimen || "-"}`,
                ]}
              />
              <DetailBulletList
                title="指南对照"
                items={[
                  `指南具体条款：${item.guideline_clause || "-"}`,
                  `冲突点：${item.conflict_point || "-"}`,
                ]}
              />
            </div>

            <div className="grid gap-4 lg:grid-cols-2">
              <DetailBulletList title="文档证据" items={item.case_evidence || []} />
              <DetailBulletList title="指南证据" items={item.kb_evidence || []} />
            </div>
          </div>
        </CollapsibleContent>
      </div>
    </Collapsible>
  );
}

function artifactKindLabel(value?: string | null): string {
  if (value === "pharma_education_card") return "用药教育卡";
  if (value === "inpatient_medication_record") return "住院药历";
  if (value === "medication_review_report") return "用药点评审查报告";
  if (value === "treatment_plan_assessment") return "治疗方案综合评估";
  if (value === "medication_reconciliation") return "用药重整";
  if (value === "clinical_decision_tree_report") return "PPI/SUP 决策树报告";
  if (value === "care_monitoring_plan") return "个性化监护计划";
  return value || "Artifact";
}

function artifactStatusLabel(value?: string | null): string {
  if (value === "completed" || value === "succeeded" || value === "ready") return "已生成";
  if (value === "degraded") return "需复核";
  if (value === "confirmed" || value === "approved") return "已确认";
  if (value === "blocked") return "已阻断";
  if (value === "failed") return "失败";
  if (value === "draft") return "草稿";
  return value || "未知";
}

function artifactPreviewLines(artifact: CaseReviewArtifact): string[] {
  const content = artifact.content_json;
  if (!content || typeof content !== "object" || Array.isArray(content)) {
    return [];
  }
  const record = content as Record<string, unknown>;
  const sections = Array.isArray(record.sections) ? record.sections : [];
  const lines = sections
    .map((item) => {
      if (!item || typeof item !== "object" || Array.isArray(item)) return "";
      const row = item as Record<string, unknown>;
      return String(row.title || row.heading || row.section_id || "").trim();
    })
    .filter(Boolean);
  if (lines.length > 0) {
    return lines.slice(0, 4);
  }
  const summary = String(record.summary || record.overall_summary || "").trim();
  return summary ? [summary] : [];
}

function downloadBlob(blob: Blob, filename: string) {
  const url = URL.createObjectURL(blob);
  const anchor = document.createElement("a");
  anchor.href = url;
  anchor.download = filename;
  document.body.appendChild(anchor);
  anchor.click();
  anchor.remove();
  URL.revokeObjectURL(url);
}

function ReviewArtifactsPanel({
  artifacts,
  onChanged,
}: {
  artifacts: CaseReviewArtifact[];
  onChanged: () => void;
}) {
  const [editingArtifactId, setEditingArtifactId] = useState<string | null>(null);
  const [busyArtifactId, setBusyArtifactId] = useState<string | null>(null);

  const handleDownload = async (artifact: CaseReviewArtifact) => {
    setBusyArtifactId(artifact.artifact_id);
    try {
      const blob = await downloadReviewArtifactMarkdown(artifact.artifact_id);
      downloadBlob(blob, `${artifact.title || artifactKindLabel(artifact.artifact_kind)}.md`);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "下载失败");
    } finally {
      setBusyArtifactId(null);
    }
  };

  const handleSave = async (artifact: CaseReviewArtifact, value: Record<string, unknown>) => {
    setBusyArtifactId(artifact.artifact_id);
    try {
      await updateReviewArtifact(artifact.artifact_id, value);
      toast.success("已保存 artifact JSON");
      setEditingArtifactId(null);
      onChanged();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "保存失败");
    } finally {
      setBusyArtifactId(null);
    }
  };

  const handleConfirm = async (artifact: CaseReviewArtifact) => {
    setBusyArtifactId(artifact.artifact_id);
    try {
      await confirmReviewArtifact(artifact.artifact_id);
      toast.success("已标记为确认");
      onChanged();
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "确认失败");
    } finally {
      setBusyArtifactId(null);
    }
  };

  return (
    <Card className="gap-0">
      <CardHeader className="border-b border-faint">
        <CardTitle>交付物</CardTitle>
        <CardDescription>药历、点评报告、重整清单等 artifact 会在这里汇总。</CardDescription>
      </CardHeader>
      <CardContent className="space-y-3 px-6 py-4">
        {artifacts.length === 0 ? (
          <div className="rounded-lg border border-dashed border-faint bg-secondary px-4 py-6 text-center text-sm text-muted-foreground">
            暂无交付物
          </div>
        ) : (
          artifacts.map((artifact) => {
            const preview = artifactPreviewLines(artifact);
            const isBusy = busyArtifactId === artifact.artifact_id;
            const isEditing = editingArtifactId === artifact.artifact_id;
            return (
              <div key={artifact.artifact_id} className="space-y-3 rounded-lg border border-faint bg-card px-4 py-3">
                <div className="flex items-start gap-3">
                  <div className="mt-0.5 rounded-md bg-secondary p-2 text-muted-foreground">
                    <FileText className="h-4 w-4" />
                  </div>
                  <div className="min-w-0 flex-1 space-y-3">
                    <div className="flex flex-wrap items-start justify-between gap-3">
                      <div className="min-w-0">
                        <div className="truncate text-sm font-medium text-foreground">
                          {artifact.title || artifactKindLabel(artifact.artifact_kind)}
                        </div>
                        <div className="text-badge text-muted-foreground">
                          {artifactKindLabel(artifact.artifact_kind)} · {formatDateTime(artifact.created_at)}
                        </div>
                      </div>
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant="outline">{artifactStatusLabel(artifact.status)}</Badge>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => void handleDownload(artifact)}
                          disabled={isBusy}
                        >
                          <FileDown className="mr-1.5 h-3.5 w-3.5" />
                          Markdown
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => setEditingArtifactId(isEditing ? null : artifact.artifact_id)}
                          disabled={isBusy}
                        >
                          编辑 JSON
                        </Button>
                        <Button
                          type="button"
                          variant="outline"
                          size="sm"
                          onClick={() => void handleConfirm(artifact)}
                          disabled={isBusy || artifact.status === "confirmed"}
                        >
                          <CheckCircle2 className="mr-1.5 h-3.5 w-3.5" />
                          确认
                        </Button>
                      </div>
                    </div>
                    {isEditing ? (
                      <ArtifactJsonEditor
                        value={artifact.content_json}
                        saving={isBusy}
                        onCancel={() => setEditingArtifactId(null)}
                        onSave={(value) => void handleSave(artifact, value)}
                      />
                    ) : (
                      <>
                        {preview.length > 0 ? (
                          <ul className="space-y-1 text-xs leading-5 text-muted-foreground">
                            {preview.map((line, index) => (
                              <li key={`${artifact.artifact_id}-${index}`} className="truncate">
                                {line}
                              </li>
                            ))}
                          </ul>
                        ) : null}
                        <ArtifactRenderer artifact={artifact} />
                      </>
                    )}
                  </div>
                </div>
              </div>
            );
          })
        )}
      </CardContent>
    </Card>
  );
}

function StructuredFindingCard({
  runId,
  finding,
  index,
}: {
  runId: string;
  finding: FindingItem;
  index: number;
}) {
  const [open, setOpen] = useState(false);
  const alertColorToken = FINDING_RESULT_COLOR[finding.finding_type] ?? "info";
  const alertProps = findingAlertProps(alertColorToken);
  const triggerItems = formatTriggerConditions(finding.trigger_conditions);
  const reasoningItems = formatReasoningBlocks(finding.reasoning_path);
  const citationText = (Array.isArray(finding.citation_summary) ? finding.citation_summary : []).join("；") || "-";
  const summary = findingVerdictText(finding.finding_type, finding.medication_name, finding.conclusion_text);
  const allEvidence = Array.isArray(finding.evidence) ? finding.evidence : [];
  const caseEvidence = allEvidence.filter((ev) => stableEvidenceSourceKind(ev) === "case");
  const kbEvidence = allEvidence.filter((ev) => stableEvidenceSourceKind(ev) === "kb");
  const otherEvidence = allEvidence.filter((ev) => stableEvidenceSourceKind(ev) === null);

  return (
    <Collapsible open={open} onOpenChange={setOpen}>
      <div className="overflow-hidden rounded-lg border border-faint bg-card">
        <CollapsibleTrigger
          className="w-full"
          aria-label={`${open ? "收起" : "展开"}结论 ${index + 1}${finding.medication_name ? `：${finding.medication_name}` : ""}`}
        >
          <div className="flex flex-col gap-3 px-4 py-4 text-left transition-colors hover:bg-secondary sm:flex-row sm:items-start sm:justify-between">
            <div className="space-y-2">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant={statusBadgeVariant(alertColorToken)}>
                  {formatFindingTypeLabel(finding.finding_type)}
                </Badge>
                <Badge variant={riskLevelBadgeVariant(finding.risk_level)}>
                  {riskLevelLabel(finding.risk_level)}
                </Badge>
                <Badge variant="secondary" title={finding.finding_id}>
                  {compactFindingDisplayId(finding)}
                </Badge>
                {finding.source === "imported" && (
                  <Badge variant="secondary" className="text-[10px]">
                    <Sparkles className="mr-0.5 size-2.5" />LLM 辅助判定
                  </Badge>
                )}
                {finding.blocked ? <Badge variant="warning">blocked</Badge> : null}
                {finding.insufficient_cause && ["insufficient", "insufficient_info"].includes(finding.finding_type) ? (
                  <Badge variant="outline" className="text-[10px]" title={`原因：${INSUFFICIENT_CAUSE_LABEL[finding.insufficient_cause] || finding.insufficient_cause}`}>
                    {INSUFFICIENT_CAUSE_LABEL[finding.insufficient_cause] || finding.insufficient_cause}
                  </Badge>
                ) : null}
                {finding.degraded_from ? (
                  <Badge variant="outline" className="text-[10px] text-warning-fg">
                    原判定：{formatFindingTypeLabel(finding.degraded_from)}
                  </Badge>
                ) : null}
              </div>
              <div className="text-sm font-semibold text-foreground">
                结论 {index + 1}
                {finding.medication_name ? ` · ${finding.medication_name}` : ""}
              </div>
              <p className="line-clamp-2 text-sm leading-6 text-muted-foreground">
                {summary}
              </p>
            </div>
            <div className="flex items-center gap-2 text-xs text-muted-foreground">
              <span>{open ? "收起详情" : "展开详情"}</span>
              <ChevronDown className={cn("size-4 transition-transform", open && "rotate-180")} />
            </div>
          </div>
        </CollapsibleTrigger>
        <CollapsibleContent>
          <Separator />
          <div className="space-y-4 px-4 py-4">
            <Alert variant={alertProps.variant} className={alertProps.className}>
              {alertProps.icon}
              <AlertTitle>{summary}</AlertTitle>
              <AlertDescription>
                {finding.recommendation || "暂无额外建议。"}
              </AlertDescription>
            </Alert>

            <div className="grid gap-4 lg:grid-cols-[minmax(0,1fr)_300px]">
              <div className="space-y-4">
                <DetailBulletList
                  title="触发条件"
                  items={triggerItems.map((item) => `${item.label}：${item.value}`)}
                />
                <DetailBulletList
                  title="推理链路"
                  items={reasoningItems}
                />
              </div>

              <div className="space-y-4">
                <DetailBulletList
                  title="结论摘要"
                  items={[
                    `建议：${finding.recommendation || "-"}`,
                    `置信度：${finding.confidence_score ?? "-"}`,
                    `文献引用摘要：${citationText}`,
                  ]}
                />
              </div>
            </div>

            {caseEvidence.length > 0 && (
              <div className="space-y-2">
                <div className="text-sm font-medium text-foreground">病历证据明细</div>
                <EvidenceTableBlock runId={runId} evidence={caseEvidence} />
              </div>
            )}

            {kbEvidence.length > 0 && (
              <div className="space-y-2">
                <div className="text-sm font-medium text-foreground">指南证据明细</div>
                <EvidenceTableBlock runId={runId} evidence={kbEvidence} />
              </div>
            )}

            {otherEvidence.length > 0 && (
              <DetailBulletList
                title="其他证据"
                items={otherEvidence.map((ev) => `[${ev.doc_title || "未标注文档"}] ${normalizeQuote(ev.quote_text)}`)}
              />
            )}

            {caseEvidence.length === 0 && kbEvidence.length === 0 && otherEvidence.length === 0 && (
              <div className="text-xs text-muted-foreground px-1">无证据</div>
            )}
          </div>
        </CollapsibleContent>
      </div>
    </Collapsible>
  );
}

type ReviewDetailPageViewProps = {
  runId: string;
  breadcrumbs?: Array<{ label: string; href?: string }>;
  buildRetryHref?: (runId: string) => string;
  runControls?: React.ReactNode;
};

export function ReviewDetailPageView({
  runId,
  runControls,
  breadcrumbs = [{ label: "运行详情", href: "/skill-runs" }, { label: "分析详情" }],
  buildRetryHref = (nextRunId: string) => `/skill-runs/${nextRunId}`,
}: ReviewDetailPageViewProps): JSX.Element {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const { user } = useAuth();
  const [detail, setDetail] = useState<ReviewDetail | null>(null);
  const [caseSkillRuns, setCaseSkillRuns] = useState<CaseSkillRun[]>([]);
  const [caseSkillRunsError, setCaseSkillRunsError] = useState<string | null>(null);
  const [includeSupersededRuns, setIncludeSupersededRuns] = useState(false);
  const [loading, setLoading] = useState(false);
  const [shared, setShared] = useState(false);
  const [retryingCaseSkillRunId, setRetryingCaseSkillRunId] = useState<string | null>(null);

  const isOwnerOrAdmin = user?.role === "admin" || detail?.owner_user_id === user?.user_id;
  const rootTab = searchParams.get("tab") === "case-processing" ? "case-processing" : "results";
  const onRootTabChange = useCallback((value: string) => {
    const params = new URLSearchParams(searchParams.toString());
    if (value === "case-processing") {
      params.set("tab", "case-processing");
      if (!params.get("processingTab")) {
        params.set("processingTab", "pages");
      }
    } else {
      params.delete("tab");
      params.delete("processingTab");
      params.delete("page");
      params.delete("q");
      params.delete("sectionType");
      params.delete("finding");
      params.delete("evidence");
      params.delete("sourceScope");
      params.delete("compare");
      params.delete("includeText");
    }
    const query = params.toString();
    router.replace(`${pathname}${query ? `?${query}` : ""}`, { scroll: false });
  }, [pathname, router, searchParams]);

  const load = useCallback(async (options?: { silent?: boolean }): Promise<void> => {
    const silent = options?.silent === true;
    if (!silent) {
      setLoading(true);
    }
    setCaseSkillRunsError(null);
    try {
      const [data, caseSkillRunResult] = await Promise.all([
        getReviewDetail(runId),
        getReviewCaseSkillRuns(runId, includeSupersededRuns).catch((error: unknown) => {
          setCaseSkillRunsError(error instanceof Error ? error.message : "加载技能运行失败");
          return { case_skill_runs: [] };
        }),
      ]);
      setDetail(data);
      setCaseSkillRuns(caseSkillRunResult.case_skill_runs);
      setShared(data.visibility_scope === "shared");
    } catch (error) {
      if (!silent) {
        toast.error(error instanceof Error ? error.message : "加载详情失败");
      }
    } finally {
      if (!silent) {
        setLoading(false);
      }
    }
  }, [includeSupersededRuns, runId]);

  useEffect(() => {
    if (!runId) {
      return;
    }
    void load();
  }, [runId, load]);

  const shouldAutoRefresh = useMemo(() => {
    const reviewStatus = String(detail?.status || "");
    if (AUTO_REFRESH_REVIEW_STATUSES.has(reviewStatus)) {
      return true;
    }
    return caseSkillRuns.some((run) => AUTO_REFRESH_CASE_SKILL_RUN_STATUSES.has(run.status));
  }, [caseSkillRuns, detail?.status]);

  useEffect(() => {
    if (!runId || !shouldAutoRefresh) {
      return;
    }
    const intervalId = window.setInterval(() => {
      void load({ silent: true });
    }, 5000);
    return () => window.clearInterval(intervalId);
  }, [load, runId, shouldAutoRefresh]);

  async function onToggleShare(): Promise<void> {
    if (!runId) return;
    try {
      const newScope = shared ? "user" : "shared";
      await setReviewVisibility(runId, newScope);
      setShared(!shared);
      toast.success(shared ? "已取消分享" : "已分享此报告");
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "操作失败");
    }
  }

  async function onRetry(): Promise<void> {
    if (!runId) {
      return;
    }
    try {
      const result = await retryReview(runId);
      toast.success(`已创建重跑任务 ${result.run_id}`);
      router.push(buildRetryHref(result.run_id));
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "重跑失败");
    }
  }

  async function onRetryCaseSkillRun(run: CaseSkillRun): Promise<void> {
    if (!runId || !run.case_skill_run_id) {
      return;
    }
    setRetryingCaseSkillRunId(run.case_skill_run_id);
    try {
      const result = await retryCaseSkillRun(runId, run.case_skill_run_id);
      toast.success(`已排队重跑 ${result.case_skill_run.skill_id || "skill"}`);
      setIncludeSupersededRuns(true);
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "重跑 skill 失败");
    } finally {
      setRetryingCaseSkillRunId(null);
    }
  }

  async function onCancel(): Promise<void> {
    if (!runId || !detail) {
      return;
    }
    try {
      const result = await cancelSkillRun(runId);
      toast.success(getCancelSkillRunToastMessage(result.status));
      await load();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "取消失败");
    }
  }

  async function onDownload(format: "markdown" | "pdf" | "doctor_markdown"): Promise<void> {
    if (!runId) {
      return;
    }

    try {
      const blob = await downloadReviewReport(runId, format);
      const url = URL.createObjectURL(blob);
      const anchor = document.createElement("a");
      anchor.href = url;
      if (format === "pdf") {
        anchor.download = `${runId}.pdf`;
      } else if (format === "doctor_markdown") {
        anchor.download = `${runId}.doctor.md`;
      } else {
        anchor.download = `${runId}.md`;
      }
      document.body.appendChild(anchor);
      anchor.click();
      document.body.removeChild(anchor);
      URL.revokeObjectURL(url);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "导出失败");
    }
  }

  const metaItems = detail
    ? [
        { label: "案例名称", value: detail.case_name || "-" },
        { label: "案例标识", value: detail.patient_id_masked || "-" },
        { label: "总体结论", value: detail.overall_summary || "-" },
        { label: "模型", value: detail.model_info },
        { label: "技能版本", value: (Array.isArray(detail.skill_versions_used) ? detail.skill_versions_used : []).join(", ") || "-" },
        { label: "知识库快照", value: detail.kb_snapshot_id || "-" },
        { label: "创建时间", value: formatDateTime(detail.created_at) },
        { label: "结束时间", value: formatDateTime(detail.ended_at) },
        { label: "耗时", value: formatDuration(detail.duration_ms) }
      ]
    : [];
  const llmRuntimeFailure = useMemo(
    () => getLlmRuntimeFailure(detail),
    [detail],
  );
  const rawFindings = useMemo(
    () => (Array.isArray(detail?.findings) ? detail.findings : []),
    [detail?.findings],
  );
  const findings = useMemo(
    () => (llmRuntimeFailure ? [] : rawFindings),
    [llmRuntimeFailure, rawFindings],
  );
  const reviewArtifacts = useMemo(
    () => (Array.isArray(detail?.artifacts) ? detail.artifacts : []),
    [detail?.artifacts],
  );
  const doctorItems = useMemo(
    () => (llmRuntimeFailure ? [] : detail?.doctor_report?.items || []),
    [llmRuntimeFailure, detail?.doctor_report?.items],
  );
  const issueItems = useMemo(
    () => doctorItems.filter(isIssueFinding),
    [doctorItems],
  );
  const otherDoctorItems = useMemo(
    () => doctorItems.filter((item) => !isIssueFinding(item)),
    [doctorItems],
  );
  const findingStats = useMemo(
    () => ({
      issue: findings.filter((item) => item.finding_type === "issue" || item.finding_type === "unreasonable").length,
      verify: findings.filter((item) => item.finding_type === "needs_plan" || item.finding_type === "to_verify").length,
      ok: findings.filter((item) => item.finding_type === "ok" || item.finding_type === "reasonable").length,
      insufficient: findings.filter((item) => item.finding_type === "insufficient" || item.finding_type === "insufficient_info").length,
    }),
    [findings],
  );
  const tableBatchReport = useMemo(
    () => objectRecord(detail?.table_batch_report),
    [detail?.table_batch_report],
  );
  const hasTableBatchReport = Object.keys(tableBatchReport).length > 0
    && (
      detail?.result_schema_version === "table_batch_report_v2"
      || objectRecord(tableBatchReport.human_facing_views).prescription_screening_table !== undefined
    );
  const detailStatusMeta = getReviewDetailStatusMeta(detail?.status);

  return (
    <>
      <Header breadcrumbs={breadcrumbs} />
      <Main>
        {runControls}
        <div className="mx-auto flex max-w-[1280px] flex-col gap-6">
          {loading ? (
            <Card>
              <CardContent className="space-y-4 px-6 py-6">
                <Skeleton className="h-8 w-40" />
                <Skeleton className="h-20 w-full" />
                <Skeleton className="h-24 w-full" />
                <Skeleton className="h-72 w-full" />
              </CardContent>
            </Card>
          ) : !detail ? (
            <Card>
              <CardContent className="py-10 text-center text-muted-foreground">
                暂无数据
              </CardContent>
            </Card>
          ) : (
            <>
              <section className="relative overflow-hidden rounded-lg border border-border bg-card">
                <div className="relative flex flex-col gap-6 px-6 py-7 sm:px-8">
                  <div className="flex flex-col gap-5 xl:flex-row xl:items-start xl:justify-between">
                    <div className="space-y-4">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant={statusBadgeVariant(detailStatusMeta.color)}>
                          状态: {detailStatusMeta.label}
                        </Badge>
                        {detail.clinical_outcome ? (
                          <Badge variant={statusBadgeVariant(CLINICAL_OUTCOME_COLOR[detail.clinical_outcome] ?? "default")}>
                            临床结论: {CLINICAL_OUTCOME_LABEL[detail.clinical_outcome] ?? detail.clinical_outcome}
                          </Badge>
                        ) : null}
                        <Badge variant={statusBadgeVariant(detail.final_outcome === "insufficient_info" ? "gold" : detail.final_outcome === "blocked" ? "warning" : "blue")}>
                          流程结论: {FINAL_OUTCOME_LABEL[detail.final_outcome] ?? detail.final_outcome}
                        </Badge>
                        <Badge variant="secondary">风险: {riskLevelLabel(detail.overall_risk_level)}</Badge>
                      </div>

                      <div className="space-y-2">
                        <h1 className="text-2xl font-semibold tracking-tight text-foreground sm:text-3xl">
                          {detail.case_name || `分析详情 ${runId}`}
                        </h1>
                        <p className="max-w-[70ch] text-sm leading-7 text-muted-foreground">
                          {detail.overall_summary || "本次运行已生成结构化 findings 与完整分析报告，可展开查看证据、推理链路和处理建议。"}
                        </p>
                        <AnswerSourcesWithReviewPreview grounding={detail.knowledge_grounding} runId={runId} />
                      </div>

                      <div className="flex flex-wrap gap-2 text-xs text-muted-foreground">
                        <span>任务 ID: {runId}</span>
                        <span>·</span>
                        <span>案例标识: {detail.patient_id_masked || "-"}</span>
                        <span>·</span>
                        <span>创建时间: {formatDateTime(detail.created_at)}</span>
                      </div>
                    </div>

                    <div className="flex flex-wrap gap-2 xl:max-w-[420px] xl:justify-end">
                      {/* Approval status banner */}
                      {detail.approval_status === "pending" ? (
                        <Badge variant="default" className="mr-auto self-center">
                          待审批 — 需部门主管确认后才能导出
                        </Badge>
                      ) : detail.approval_status === "approved" ? (
                        <Badge variant="success" className="mr-auto self-center">
                          已审批{detail.approved_by ? ` (${detail.approved_by})` : ""}
                        </Badge>
                      ) : null}

                      {(detail.can_share ?? isOwnerOrAdmin) ? (
                        <Button
                          variant="outline"
                          onClick={() => void onToggleShare()}
                          title={shared ? "取消分享" : "分享给团队"}
                        >
                          {shared ? <Lock className="size-4" /> : <Share2 className="size-4" />}
                          {shared ? "取消分享" : "分享"}
                        </Button>
                      ) : null}
                      <Button
                        variant="outline"
                        onClick={() => void onDownload("markdown")}
                        disabled={detail.can_export === false}
                        title={detail.can_export === false ? "需审批通过后才能导出" : undefined}
                      >
                        <FileDown className="size-4" />
                        导出 Markdown
                      </Button>
                      <Button
                        variant="outline"
                        onClick={() => void onDownload("doctor_markdown")}
                        disabled={detail.can_export === false}
                        title={detail.can_export === false ? "需审批通过后才能导出" : undefined}
                      >
                        <BookText className="size-4" />
                        导出完整报告
                      </Button>
                      {detail.can_approve ? (
                        <Button
                          variant="default"
                          onClick={async () => {
                            try {
                              await approveReview(runId);
                              toast.success("已审批通过，报告可以导出了");
                              void load();
                            } catch (error) {
                              toast.error(error instanceof Error ? error.message : "审批失败");
                            }
                          }}
                        >
                          <CheckCircle2 className="size-4" />
                          确认放行
                        </Button>
                      ) : null}
                      {!runControls && (detail.can_retry ?? isOwnerOrAdmin) ? (
                        <Button variant="outline" onClick={() => void onRetry()}>
                          <RotateCcw className="size-4" />
                          重跑
                        </Button>
                      ) : null}
                      {!runControls && (detail.can_retry ?? isOwnerOrAdmin) &&
                      isCancellableSkillRunStatus(detail.status) ? (
                        <Button
                          variant="outline"
                          onClick={() => void onCancel()}
                          disabled={detail.status === "cancel_requested"}
                        >
                          <XCircle className="size-4" />
                          {detail.status === "cancel_requested" ? "取消中" : "取消运行"}
                        </Button>
                      ) : null}
                    </div>
                  </div>
                </div>
              </section>

              <Tabs value={rootTab} onValueChange={onRootTabChange} className="space-y-6">
                <TabsList className="w-full justify-start">
                  <TabsTrigger value="results">运行结果</TabsTrigger>
                  <TabsTrigger value="case-processing">病历拆解</TabsTrigger>
                </TabsList>

                <TabsContent value="results" className="space-y-6">
                  {llmRuntimeFailure ? (
                    <Alert className="border-warning-border bg-warning-bg text-warning-fg">
                      <AlertTriangle className="h-4 w-4" />
                      <AlertTitle>模型调用失败，未完成内涵质控</AlertTitle>
                      <AlertDescription>
                        本次没有把模型调用失败或漏答检查点展示为质控问题。请处理模型服务后重跑。
                        {llmRuntimeFailure.code ? ` 错误码：${llmRuntimeFailure.code}` : ""}
                      </AlertDescription>
                    </Alert>
                  ) : detail.status === "failed" ? (
                    <Alert variant="destructive">
                      <AlertCircle className="h-4 w-4" />
                      <AlertTitle>本次分析执行异常</AlertTitle>
                      <AlertDescription>
                        {Array.isArray(detail.errors) && detail.errors.length > 0
                          ? JSON.stringify(detail.errors[0], null, 2)
                          : "流程执行失败，请重试。"}
                      </AlertDescription>
                    </Alert>
                  ) : detail.status === "blocked" ? (
                    <Alert className="border-warning-border bg-warning-bg text-warning-fg">
                      <AlertTriangle className="h-4 w-4" />
                      <AlertTitle>本次分析被阻断</AlertTitle>
                      <AlertDescription>
                        {(() => {
                          const first = Array.isArray(detail.errors) && detail.errors.length > 0 ? detail.errors[0] : null;
                          if (first && typeof first === "object") {
                            const msg = (first as Record<string, unknown>).message;
                            if (typeof msg === "string" && msg.trim()) return msg;
                            return JSON.stringify(first, null, 2);
                          }
                          return detail.overall_summary || "知识库文献未绑定或未就绪，请先完成绑定后重试。";
                        })()}
                      </AlertDescription>
                    </Alert>
                  ) : detail.status === "partial_failed" ? (
                    <Alert className="border-warning-border bg-warning-bg text-warning-fg">
                      <AlertTriangle className="h-4 w-4" />
                      <AlertTitle>部分 skill 失败</AlertTitle>
                      <AlertDescription>
                        报告只展示已成功 skill 的 findings 和交付物。请查看右侧技能运行卡，必要时重跑失败项。
                      </AlertDescription>
                    </Alert>
                  ) : Array.isArray(detail.errors) && detail.errors.length > 0 ? (
                    <Alert className="border-warning-border bg-warning-bg text-warning-fg">
                      <AlertTriangle className="h-4 w-4" />
                      <AlertTitle>本次分析包含告警</AlertTitle>
                      <AlertDescription>{JSON.stringify(detail.errors[0], null, 2)}</AlertDescription>
                    </Alert>
                  ) : null}

                  <div className="grid gap-6 xl:grid-cols-[minmax(0,1fr)_320px]">
                <div className="space-y-6">
                  <Card className="gap-0">
                    <CardHeader className="border-b border-faint">
                      <CardTitle>任务概览</CardTitle>
                      <CardDescription>汇总案例、模型、技能版本、知识库快照和运行时间等关键信息。</CardDescription>
                    </CardHeader>
                    <CardContent className="px-6 py-5">
                      <MetaGrid items={metaItems} />
                    </CardContent>
                  </Card>

                  {detail.platform_context && (
                    <PlatformContextSection context={detail.platform_context} />
                  )}

                  {(() => {
                    const traceObj = detail.trace as Record<string, unknown> | null | undefined;
                    const unitOutcomesRaw = traceObj?.unit_outcomes;
                    if (!Array.isArray(unitOutcomesRaw) || unitOutcomesRaw.length === 0) return null;
                    return (
                      <Card className="gap-0">
                        <CardHeader className="border-b border-faint">
                          <CardTitle className="text-base">执行明细</CardTitle>
                          <CardDescription>每个检查点的判断结果，包括 pass/na 等非 finding 项</CardDescription>
                        </CardHeader>
                        <CardContent className="px-6 py-5">
                          <CheckpointOutcomesPanel
                            outcomes={unitOutcomesRaw as CheckpointOutcome[]}
                            summary={traceObj?.outcome_summary as OutcomeSummary | undefined}
                            llmEvents={traceObj?.llm_events as Array<Record<string, unknown>> | undefined}
                          />
                        </CardContent>
                      </Card>
                    );
                  })()}

                  {/* v7: Platform document outputs (summary/education) */}
                  {detail.platform_document_outputs && detail.platform_document_outputs.length > 0 && (
                    <Card className="gap-0">
                      <CardHeader className="border-b border-faint">
                        <CardTitle className="text-base">文档输出</CardTitle>
                        <CardDescription>
                          审查过程中生成的总结和宣教文档
                        </CardDescription>
                      </CardHeader>
                      <CardContent className="space-y-4 px-6 py-5">
                        {detail.platform_document_outputs.map((doc, idx) => (
                          <div key={idx} className="space-y-2">
                            <div className="flex items-center gap-2">
                              <Badge variant={doc.error ? "destructive" : "default"}>
                                {doc.unit_type === "education" ? "患者教育" : "专业总结"}
                              </Badge>
                              <span className="text-sm font-medium">{doc.unit_name}</span>
                              {doc.error && (
                                <Badge variant="outline" className="text-destructive">
                                  <AlertTriangle className="mr-1 size-3" />
                                  校验未通过
                                </Badge>
                              )}
                            </div>
                            {doc.error ? (
                              <Alert variant="destructive">
                                <AlertCircle className="size-4" />
                                <AlertDescription>{doc.error}</AlertDescription>
                              </Alert>
                            ) : doc.output ? (
                              <div className="rounded-md border p-4 space-y-3">
                                {doc.output.title && (
                                  <h4 className="text-sm font-semibold">{doc.output.title}</h4>
                                )}
                                {doc.output.summary && (
                                  <p className="text-sm text-muted-foreground">{doc.output.summary}</p>
                                )}
                                {doc.output.body && (
                                  <p className="text-sm">{doc.output.body}</p>
                                )}
                                {doc.output.sections?.map((sec, si) => (
                                  <div key={si} className="space-y-1">
                                    {sec.heading && <h5 className="text-sm font-medium">{sec.heading}</h5>}
                                    {sec.content && <p className="text-sm text-muted-foreground">{sec.content}</p>}
                                    {sec.evidence_quote && (
                                      <blockquote className="border-l-2 border-muted pl-3 text-xs text-muted-foreground italic">
                                        {sec.evidence_quote}
                                      </blockquote>
                                    )}
                                  </div>
                                ))}
                                {doc.output.key_points && doc.output.key_points.length > 0 && (
                                  <div>
                                    <h5 className="text-sm font-medium mb-1">要点</h5>
                                    <ul className="list-disc list-inside text-sm space-y-0.5">
                                      {doc.output.key_points.map((kp, ki) => (
                                        <li key={ki}>{kp}</li>
                                      ))}
                                    </ul>
                                  </div>
                                )}
                                {doc.output.safety_warnings && doc.output.safety_warnings.length > 0 && (
                                  <Alert>
                                    <AlertTriangle className="size-4" />
                                    <AlertTitle>安全提示</AlertTitle>
                                    <AlertDescription>
                                      <ul className="list-disc list-inside text-sm">
                                        {doc.output.safety_warnings.map((w, wi) => (
                                          <li key={wi}>{w}</li>
                                        ))}
                                      </ul>
                                    </AlertDescription>
                                  </Alert>
                                )}
                              </div>
                            ) : null}
                          </div>
                        ))}
                      </CardContent>
                    </Card>
                  )}

                  {hasTableBatchReport ? (
                    <TableBatchBusinessReport report={tableBatchReport} />
                  ) : null}

                  {detail.doctor_report && !llmRuntimeFailure ? (
                    <Card className="gap-0">
                      <CardHeader className="border-b border-faint">
                        <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
                          <div className="space-y-2">
                            <CardTitle className="text-base">完整分析报告</CardTitle>
                            <CardDescription>
                              问题项和其他项分开展示；整卡可折叠，展开后再看病例/指南证据。
                            </CardDescription>
                          </div>
                          <Button variant="outline" size="sm" onClick={() => void onDownload("doctor_markdown")}>
                            <FileDown className="size-4" />
                            导出完整报告
                          </Button>
                        </div>
                      </CardHeader>
                      <CardContent className="space-y-5 px-6 py-5">
                        <Alert className="border-info-border bg-info-bg text-info-fg">
                          <Info className="h-4 w-4" />
                          <AlertTitle>{detail.doctor_report.headline || "完整报告已生成。"}</AlertTitle>
                        </Alert>

                        <div className="grid gap-3 sm:grid-cols-3">
                          <SummaryMetric label="不合理项" value={String(detail.doctor_report.counts?.issue ?? 0)} />
                          <SummaryMetric label="待核验" value={String(detail.doctor_report.counts?.needs_plan ?? 0)} />
                          <SummaryMetric label="合理项" value={String(detail.doctor_report.counts?.ok ?? 0)} />
                        </div>

                        <div className="flex items-center gap-3">
                          <Separator className="flex-1" />
                          <span className="whitespace-nowrap text-sm text-muted-foreground">不合理项（优先处理）</span>
                          <Separator className="flex-1" />
                        </div>

                        {issueItems.length === 0 ? (
                          <div className="rounded-lg border border-dashed border-faint bg-secondary px-6 py-10 text-center text-muted-foreground">
                            未识别到明确不合理项
                          </div>
                        ) : (
                          <div className="space-y-3">
                            {issueItems.map((item, idx) => (
                              <DoctorReportIssueCard
                                key={item.finding_id || `doctor-unreasonable-${idx}`}
                                item={item}
                                index={idx}
                              />
                            ))}
                          </div>
                        )}

                        <div className="flex items-center gap-3">
                          <Separator className="flex-1" />
                          <span className="whitespace-nowrap text-sm text-muted-foreground">其他项（待核验/合理）</span>
                          <Separator className="flex-1" />
                        </div>

                        {otherDoctorItems.length === 0 ? (
                          <div className="rounded-lg border border-dashed border-faint bg-secondary px-6 py-8 text-center text-muted-foreground">
                            无
                          </div>
                        ) : (
                          <div className="space-y-3">
                            {otherDoctorItems.filter(item => !["insufficient", "insufficient_info"].includes(item.finding_type)).map((item, idx) => (
                              <DoctorReportIssueCard
                                key={item.finding_id || `doctor-other-${idx}`}
                                item={item}
                                index={idx}
                              />
                            ))}
                            {otherDoctorItems.some(item => ["insufficient", "insufficient_info"].includes(item.finding_type)) && (
                              <>
                                <div className="flex items-center gap-3 pt-2">
                                  <Separator className="flex-1" />
                                  <span className="whitespace-nowrap text-xs text-muted-foreground">以下检查点因病历信息不足，暂无法给出确定性结论</span>
                                  <Separator className="flex-1" />
                                </div>
                                <div className="rounded-lg border border-faint divide-y">
                                  {otherDoctorItems.filter(item => ["insufficient", "insufficient_info"].includes(item.finding_type)).map((item, idx) => (
                                    <div key={item.finding_id || `doctor-insuf-${idx}`} className="px-4 py-2.5">
                                      <div className="flex items-center gap-2">
                                        <Badge variant="secondary" className="text-[10px]">信息不足</Badge>
                                        <span className="text-sm text-muted-foreground">{item.problem || "-"}</span>
                                      </div>
                                    </div>
                                  ))}
                                </div>
                              </>
                            )}
                          </div>
                        )}
                      </CardContent>
                    </Card>
                  ) : null}

                  <Card className="gap-0">
                    <CardHeader className="border-b border-faint">
                      <CardTitle className="text-base">结构化 Findings</CardTitle>
                      <CardDescription>
                        默认折叠为摘要行，展开后查看触发条件、推理链路、建议与证据表。
                      </CardDescription>
                    </CardHeader>
                    <CardContent className="space-y-5 px-6 py-5">
                      {detail.status === "blocked" ? (
                        <Alert className="border-info-border bg-info-bg text-info-fg">
                          <Info className="h-4 w-4" />
                          <AlertTitle>任务已阻断，结构化 findings 已隐藏</AlertTitle>
                          <AlertDescription>请先完成知识库文献绑定并确保文献索引成功，再重新发起分析。</AlertDescription>
                        </Alert>
                      ) : findings.length === 0 ? (
                        <div className="rounded-lg border border-dashed border-faint bg-secondary px-6 py-10 text-center text-muted-foreground">
                          无 findings
                        </div>
                      ) : (
                        <div className="space-y-3">
                          {findings.map((finding, index) => (
                            <StructuredFindingCard
                              key={finding.finding_id}
                              runId={runId}
                              finding={finding}
                              index={index}
                            />
                          ))}
                        </div>
                      )}
                    </CardContent>
                  </Card>
                </div>

                <div className="space-y-4">
                  <CaseSkillRunPanel
                    runs={caseSkillRuns}
                    error={caseSkillRunsError}
                    includeSuperseded={includeSupersededRuns}
                    onToggleHistory={() => setIncludeSupersededRuns((value) => !value)}
                    retryingRunId={retryingCaseSkillRunId}
                    onRetryRun={isOwnerOrAdmin ? (run) => void onRetryCaseSkillRun(run) : undefined}
                  />
                  <ReviewArtifactsPanel artifacts={reviewArtifacts} onChanged={() => void load({ silent: true })} />

                  <Card className="gap-0">
                    <CardHeader className="border-b border-faint">
                      <CardTitle>运行快照</CardTitle>
                      <CardDescription>右侧汇总本次运行的核心数量与导出状态。</CardDescription>
                    </CardHeader>
                    <CardContent className="grid gap-3 px-6 py-4">
                      <SummaryMetric label="结构化 findings" value={String(findings.length)} />
                      <SummaryMetric label="问题项" value={String(findingStats.issue)} />
                      <SummaryMetric label="待核验" value={String(findingStats.verify)} />
                      <SummaryMetric label="合理项" value={String(findingStats.ok)} />
                      <SummaryMetric label="信息不足" value={String(findingStats.insufficient)} />
                      <SummaryMetric label="交付物" value={String(reviewArtifacts.length)} />
                    </CardContent>
                  </Card>

                  <Card className="gap-0">
                    <CardHeader className="border-b border-faint">
                      <CardTitle>证据与来源</CardTitle>
                      <CardDescription>帮助快速判断本次输出是否具备足够证据支撑。</CardDescription>
                    </CardHeader>
                    <CardContent className="grid gap-3 px-6 py-4">
                      <SummaryMetric
                        label="知识库引用"
                        value={String(detail.skill_kb_citation_count ?? 0)}
                        helper="来自指南或知识文档的引用条数"
                      />
                      <SummaryMetric
                        label="病例引用"
                        value={String(detail.case_record_citation_count ?? 0)}
                        helper="来自病例文档的引用条数"
                      />
                      <SummaryMetric
                        label="引用比例"
                        value={detail.citation_mix_ratio != null ? String(detail.citation_mix_ratio) : "-"}
                        helper="当前运行返回的 citation mix ratio"
                      />
                    </CardContent>
                  </Card>

                  <Alert>
                    <Sparkles className="h-4 w-4" />
                    <AlertTitle>阅读建议</AlertTitle>
                    <AlertDescription>
                      先看顶部总体结论，再优先展开高风险 findings；若要给医生或团队同步，可直接导出完整报告 Markdown。
                    </AlertDescription>
                  </Alert>
                </div>
              </div>
                </TabsContent>

                <TabsContent value="case-processing" className="space-y-6">
                  <CaseProcessingInspector
                    runId={runId}
                    onRefresh={() => {
                      void load({ silent: true });
                    }}
                  />
                </TabsContent>
              </Tabs>
            </>
          )}
        </div>
      </Main>
    </>
  );
}

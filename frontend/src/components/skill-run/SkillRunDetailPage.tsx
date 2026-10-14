"use client";

import { RunControls } from "./RunControls";
import { normalizeRunReturnHref, skillRunDetailHref } from "@/lib/skill-studio-navigation";
import { RunWarningContent } from "./RunWarningContent";
import { patientRecordReportText } from "@/lib/patient-record-report";

import { useCallback, useEffect, useMemo, useState } from "react";
import { Database, FileText, Layers, RefreshCcw } from "lucide-react";
import {
  type CaseProcessingPagesResponse,
  type ChartQc0603RecognitionDetail,
  type SkillRunDetail,
  type SkillRunProgressEvent,
  getCaseProcessingPages,
  getChartQc0603RecognitionDetail,
  getUnifiedSkillRunDetail,
  getUnifiedSkillRunProgress,
  getFeatureFlagsResult,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";
import { RunReportTableBatch } from "@/components/RunReportTableBatch";
import { DebugInfoPanel } from "@/components/shared/DebugInfoPanel";
import { StructuredResultPreview } from "@/components/shared/StructuredResultPreview";
import { ReviewDetailPageView } from "@/components/review-detail/ReviewDetailPageView";
import { PlatformContextSection } from "@/components/review-detail/PlatformContextSection";
import { AnswerSourcesWithPreview } from "@/components/knowledge-sources/AnswerSourcesWithPreview";
import { skillRunKnowledgeSourceOwner } from "@/lib/knowledge-source-preview";
import { WorkflowTracePanel } from "@/components/workflow/WorkflowTracePanel";
import { ChartQc0603ResultPanel } from "@/components/skill-run/ChartQc0603ResultPanel";
import { RunExecutionLog } from "@/components/skill-run/RunExecutionLog";
import { RunResultRenderer } from "@/components/skill-run/RunResultRenderer";
import { RunArtifactDownload } from "./RunArtifactDownload";
import { RunWorkbenchShell } from "@/components/skill-run/RunWorkbenchShell";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Skeleton } from "@/components/ui/skeleton";
import {
  getSkillRunEventStatusMeta,
  getSkillRunStatusMeta,
  isTerminalSkillRunStatus,
} from "@/components/skill-run/skillRunStatus";
import {
  getGeneralRunArtifacts,
  getSkillRunAnalysisResult,
  getSkillRunReportCapabilities,
  getSkillRunTableBatchReport,
  recordValue,
} from "@/components/skill-run/skillRunReportShell";

type SkillRunDetailPageProps = {
  runId: string;
};

function runBreadcrumbs() {
  const query = typeof window === 'undefined' ? new URLSearchParams() : new URLSearchParams(window.location.search);
  const href = normalizeRunReturnHref(query.get('returnTo') || query.get('return_to'));
  const path = href.split('?')[0];
  const label = path.startsWith('/my-skills') ? '我的能力' : path.startsWith('/chat') ? '任务' : path.startsWith('/scheduled-tasks') ? '定时任务' : path.startsWith('/patient-records') ? '病历中心' : path.startsWith('/skill-studio') ? '创建能力' : path.startsWith('/skills') ? '能力' : '运行记录';
  return [{ label, href }, { label: '运行详情' }];
}
function RunDetailHeader() {
  const [breadcrumbs, setBreadcrumbs] = useState([{ label: '运行记录', href: '/skill-runs' }, { label: '运行详情' }]);
  useEffect(() => setBreadcrumbs(runBreadcrumbs()), []);
  return <Header fixed breadcrumbs={breadcrumbs} />;
}

function formatDateTime(value?: string | null): string {
  if (!value) {
    return "-";
  }
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) {
    return value;
  }
  return date.toLocaleString("zh-CN", { hour12: false });
}

function formatDuration(ms?: number | null): string {
  if (ms == null) {
    return "-";
  }
  if (ms < 1000) {
    return `${ms}ms`;
  }
  const seconds = Math.floor(ms / 1000);
  if (seconds < 60) {
    return `${seconds}秒`;
  }
  const minutes = Math.floor(seconds / 60);
  return `${minutes}分${seconds % 60}秒`;
}

function runtimePathFileName(path: string): string {
  const cleaned = path.split(/[?#]/)[0]?.replace(/\/+$/, "") || "";
  return cleaned.split("/").filter(Boolean).pop() || "结果文件";
}

function userFacingRuntimeText(value: string): string {
  return value.replace(/\/(?:output|work)\/[^\s"'`<>()（）[\]【】{}，。；;：]+/g, (path) => {
    return `生成文件：${runtimePathFileName(path)}`;
  });
}

function chartQc0603Result(detail: SkillRunDetail | null): Record<string, unknown> | null {
  const analysis = detail?.analysis_result;
  if (!analysis || typeof analysis !== "object" || Array.isArray(analysis)) {
    return null;
  }
  const result = (analysis as Record<string, unknown>).chart_qc_0603_result;
  if (!result || typeof result !== "object" || Array.isArray(result)) {
    return null;
  }
  return result as Record<string, unknown>;
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function asRecordArray(value: unknown): Array<Record<string, unknown>> {
  return Array.isArray(value)
    ? value.filter((item): item is Record<string, unknown> => Boolean(item) && typeof item === "object" && !Array.isArray(item))
    : [];
}

function asText(value: unknown): string {
  if (value == null) return "";
  if (typeof value === "string") return value;
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  try {
    return JSON.stringify(value);
  } catch {
    return String(value);
  }
}

function displayValue(value: unknown): string {
  const text = asText(value).trim();
  return text || "-";
}

function rangeText(value: unknown): string {
  if (Array.isArray(value)) {
    const pages = value
      .map((item) => Number(item))
      .filter((item) => Number.isFinite(item))
      .sort((a, b) => a - b);
    if (pages.length === 1) return `P${pages[0]}`;
    if (pages.length > 1) return `P${pages[0]}-${pages[pages.length - 1]}`;
  }
  const range = asRecord(value);
  const start = range.start_page ?? range.start;
  const end = range.end_page ?? range.end;
  if (start != null || end != null) {
    return `P${displayValue(start)}-${displayValue(end)}`;
  }
  return "-";
}

type RecognitionTab = "ocr" | "normalization" | "documents" | "facts";

function ChartQc0603RecognitionPanel({ runId, onRefresh }: { runId: string; onRefresh: () => void }) {
  const [open, setOpen] = useState(false);
  const [activeTab, setActiveTab] = useState<RecognitionTab>("documents");
  const [recognition, setRecognition] = useState<ChartQc0603RecognitionDetail | null>(null);
  const [pages, setPages] = useState<CaseProcessingPagesResponse | null>(null);
  const [page, setPage] = useState(1);
  const [loading, setLoading] = useState(false);
  const [pagesLoading, setPagesLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const loadRecognition = useCallback(async () => {
    setLoading(true);
    setError(null);
    try {
      const data = await getChartQc0603RecognitionDetail(runId);
      setRecognition(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载 0603 病历识别结果失败");
    } finally {
      setLoading(false);
    }
  }, [runId]);

  useEffect(() => {
    if (!open || recognition) return;
    void loadRecognition();
  }, [loadRecognition, open, recognition]);

  useEffect(() => {
    if (!open) return;
    let cancelled = false;
    setPagesLoading(true);
    getCaseProcessingPages(runId, { page, page_size: 8 })
      .then((data) => {
        if (!cancelled) setPages(data);
      })
      .catch(() => {
        if (!cancelled) setPages(null);
      })
      .finally(() => {
        if (!cancelled) setPagesLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [open, page, runId]);

  const map = recognition?.medical_record_map || {};
  const documents = asRecordArray(map.documents);
  const inventory = asRecordArray(map.document_inventory);
  const qcReadyFacts = asRecordArray(map.qc_ready_facts);
  const extractedFacts = asRecordArray(map.extracted_facts);
  const timeline = asRecordArray(map.timeline);
  const normalizationDebug = asRecord(map.normalization_debug);
  const normalizationCounts = asRecord(normalizationDebug.counts);
  const factCount = qcReadyFacts.length + extractedFacts.length + timeline.length;
  const maxPage = Math.max(1, Math.ceil((pages?.total || 0) / (pages?.page_size || 8)));
  const normalizationHintCount = Number(normalizationCounts.candidate_hints || 0);

  const navItems: Array<{ key: RecognitionTab; label: string; count: number; icon: JSX.Element }> = [
    { key: "ocr", label: "OCR页文本", count: pages?.total || 0, icon: <FileText className="h-4 w-4" /> },
    { key: "normalization", label: "标题规范化", count: normalizationHintCount, icon: <FileText className="h-4 w-4" /> },
    { key: "documents", label: "识别文书", count: documents.length, icon: <Layers className="h-4 w-4" /> },
    { key: "facts", label: "病历事实", count: factCount, icon: <Database className="h-4 w-4" /> },
  ];

  return (
    <Card className="gap-0">
      <CardHeader className="border-b border-faint pb-4">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
          <div>
            <CardTitle className="text-base">病历拆解结果</CardTitle>
            <p className="mt-1 text-sm text-muted-foreground">查看本次 run 使用的 OCR 页文本、0603 文书地图和后置事实层。</p>
          </div>
          <div className="flex flex-wrap gap-2">
            {open ? (
              <Button
                variant="outline"
                onClick={() => {
                  onRefresh();
                  setRecognition(null);
                  void loadRecognition();
                }}
                disabled={loading}
              >
                <RefreshCcw className="h-4 w-4" />
                刷新识别结果
              </Button>
            ) : null}
            <Button variant={open ? "secondary" : "outline"} onClick={() => setOpen((value) => !value)}>
              {open ? "收起" : "查看病历拆解"}
            </Button>
          </div>
        </div>
      </CardHeader>
      {open ? (
        <CardContent className="space-y-4 px-6 py-5">
          {error ? (
            <Alert variant="destructive">
              <AlertDescription>{error}</AlertDescription>
            </Alert>
          ) : null}
          {loading && !recognition ? (
            <div className="space-y-3">
              <Skeleton className="h-10 w-64" />
              <Skeleton className="h-72 w-full" />
            </div>
          ) : (
            <>
              <div className="grid gap-3 md:grid-cols-4">
                <div className="rounded-[8px] border border-faint bg-secondary px-4 py-3">
                  <div className="text-xs text-muted-foreground">地图状态</div>
                  <div className="mt-1 text-sm font-medium">{displayValue(recognition?.map_record.status)}</div>
                </div>
                <div className="rounded-[8px] border border-faint bg-secondary px-4 py-3">
                  <div className="text-xs text-muted-foreground">地图来源</div>
                  <div className="mt-1 text-sm font-medium">{displayValue(map.source)}</div>
                </div>
                <div className="rounded-[8px] border border-faint bg-secondary px-4 py-3">
                  <div className="text-xs text-muted-foreground">更新时间</div>
                  <div className="mt-1 text-sm font-medium">{formatDateTime(recognition?.map_record.updated_at)}</div>
                </div>
                <div className="rounded-[8px] border border-faint bg-secondary px-4 py-3">
                  <div className="text-xs text-muted-foreground">事实层</div>
                  <div className="mt-1 text-sm font-medium">{factCount} 条</div>
                </div>
              </div>

              <div className="grid gap-4 lg:grid-cols-[220px_minmax(0,1fr)]">
                <div className="space-y-2">
                  {navItems.map((item) => (
                    <button
                      key={item.key}
                      type="button"
                      onClick={() => setActiveTab(item.key)}
                      className={`flex w-full items-center justify-between rounded-[8px] border px-3 py-2 text-left text-sm transition ${
                        activeTab === item.key ? "border-primary bg-accent text-primary" : "border-faint bg-background hover:bg-secondary"
                      }`}
                    >
                      <span className="flex items-center gap-2">
                        {item.icon}
                        {item.label}
                      </span>
                      <Badge variant={activeTab === item.key ? "info" : "secondary"}>{item.count}</Badge>
                    </button>
                  ))}
                </div>
                <div className="min-w-0 rounded-[8px] border border-faint bg-background">
                  {activeTab === "ocr" ? (
                    <OcrPagesPane pages={pages} loading={pagesLoading} page={page} maxPage={maxPage} onPageChange={setPage} />
                  ) : activeTab === "normalization" ? (
                    <NormalizationPane normalizationDebug={normalizationDebug} />
                  ) : activeTab === "documents" ? (
                    <DocumentsPane documents={documents} inventory={inventory} />
                  ) : (
                    <FactsPane qcReadyFacts={qcReadyFacts} extractedFacts={extractedFacts} timeline={timeline} caseFeatures={asRecord(map.case_features)} possibleCaseFeatures={asRecord(map.possible_case_features)} />
                  )}
                </div>
              </div>
            </>
          )}
        </CardContent>
      ) : null}
    </Card>
  );
}

function OcrPagesPane({
  pages,
  loading,
  page,
  maxPage,
  onPageChange,
}: {
  pages: CaseProcessingPagesResponse | null;
  loading: boolean;
  page: number;
  maxPage: number;
  onPageChange: (page: number) => void;
}) {
  if (loading) {
    return <div className="p-4"><Skeleton className="h-72 w-full" /></div>;
  }
  const items = pages?.items || [];
  return (
    <div className="space-y-4 p-4">
      <div className="flex flex-wrap items-center justify-between gap-3">
        <div>
          <div className="text-sm font-medium">OCR页文本</div>
          <p className="mt-1 text-xs text-muted-foreground">按页展示本次 run 的主文本，不在这里重新 OCR。</p>
        </div>
        <div className="flex items-center gap-2 text-xs text-muted-foreground">
          第 {page} / {maxPage} 页
          <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => onPageChange(page - 1)}>上一页</Button>
          <Button variant="outline" size="sm" disabled={page >= maxPage} onClick={() => onPageChange(page + 1)}>下一页</Button>
        </div>
      </div>
      {items.length === 0 ? (
        <div className="rounded-[8px] border border-dashed border-faint px-4 py-8 text-center text-sm text-muted-foreground">暂无 OCR 页文本。</div>
      ) : (
        <div className="space-y-3">
          {items.map((item) => (
            <div key={item.pdf_page_id || `${item.source_file_id}-${item.page_number}`} className="rounded-[8px] border border-faint">
              <div className="flex flex-wrap items-center gap-2 border-b border-faint px-3 py-2">
                <Badge variant="outline">P{item.page_number ?? "-"}</Badge>
                <span className="text-sm font-medium">{item.display_name || item.source_file_id || "-"}</span>
                <Badge variant="secondary">{item.text_source || "unknown"}</Badge>
              </div>
              <pre className="max-h-72 overflow-auto whitespace-pre-wrap bg-secondary p-3 text-xs leading-6">{item.main_text || ""}</pre>
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function NormalizationPane({ normalizationDebug }: { normalizationDebug: Record<string, unknown> }) {
  const counts = asRecord(normalizationDebug.counts);
  const pages = asRecordArray(normalizationDebug.pages);
  const candidates = asRecordArray(normalizationDebug.candidate_hints);
  const weakHints = asRecordArray(normalizationDebug.weak_or_rejected_hints);
  const hasDebug = pages.length > 0 || candidates.length > 0 || weakHints.length > 0;

  if (!hasDebug) {
    return (
      <div className="space-y-3 p-4">
        <div>
          <div className="text-sm font-medium">标题规范化</div>
          <p className="mt-1 text-xs text-muted-foreground">当前地图未保存标题规范化调试信息。重新生成病历地图后会展示。</p>
        </div>
        <div className="rounded-[8px] border border-dashed border-faint px-4 py-8 text-center text-sm text-muted-foreground">暂无标题规范化结果。</div>
      </div>
    );
  }

  return (
    <div className="space-y-4 p-4">
      <div>
        <div className="text-sm font-medium">标题规范化</div>
        <p className="mt-1 text-xs text-muted-foreground">对比 OCR 原始行、去 HTML 后的标题行，以及后端生成的文书候选。</p>
      </div>
      <div className="grid gap-3 md:grid-cols-4">
        <div className="rounded-[8px] border border-faint bg-secondary px-3 py-2">
          <div className="text-xs text-muted-foreground">页数</div>
          <div className="mt-1 text-sm font-medium">{displayValue(counts.pages ?? pages.length)}</div>
        </div>
        <div className="rounded-[8px] border border-faint bg-secondary px-3 py-2">
          <div className="text-xs text-muted-foreground">候选</div>
          <div className="mt-1 text-sm font-medium">{displayValue(counts.candidate_hints ?? candidates.length)}</div>
        </div>
        <div className="rounded-[8px] border border-faint bg-secondary px-3 py-2">
          <div className="text-xs text-muted-foreground">强命中</div>
          <div className="mt-1 text-sm font-medium">{displayValue(counts.strong_hints)}</div>
        </div>
        <div className="rounded-[8px] border border-faint bg-secondary px-3 py-2">
          <div className="text-xs text-muted-foreground">弱/拒绝</div>
          <div className="mt-1 text-sm font-medium">{displayValue(counts.weak_hints ?? weakHints.length)}</div>
        </div>
      </div>

      {candidates.length > 0 ? (
        <div className="space-y-2">
          <div className="text-sm font-medium">文书候选命中</div>
          <div className="space-y-2">
            {candidates.slice(0, 60).map((hint, index) => (
              <div key={`${displayValue(hint.line_id)}-${displayValue(hint.doc_type)}-${index}`} className="rounded-[8px] border border-faint bg-secondary px-3 py-2">
                <div className="flex flex-wrap items-center gap-2">
                  <Badge variant={displayValue(hint.strength) === "strong" ? "success" : displayValue(hint.strength) === "medium" ? "info" : "warning"}>{displayValue(hint.strength)}</Badge>
                  <Badge variant="outline">{displayValue(hint.doc_type)}</Badge>
                  <span className="text-xs text-muted-foreground">{displayValue(hint.line_id)} · title_rank {displayValue(hint.title_rank)}</span>
                  <span className="text-xs text-muted-foreground">keyword：{displayValue(hint.matched_keyword)}</span>
                </div>
                <div className="mt-2 grid gap-2 text-xs lg:grid-cols-2">
                  <pre className="max-h-28 overflow-auto whitespace-pre-wrap rounded-[8px] bg-background p-2 leading-5">raw: {displayValue(hint.line_text)}</pre>
                  <pre className="max-h-28 overflow-auto whitespace-pre-wrap rounded-[8px] bg-background p-2 leading-5">title: {displayValue(hint.title_text || hint.plain_text)}</pre>
                </div>
                {hint.reason ? <div className="mt-2 text-xs text-muted-foreground">原因：{displayValue(hint.reason)}</div> : null}
              </div>
            ))}
          </div>
        </div>
      ) : null}

      {pages.length > 0 ? (
        <div className="space-y-3">
          <div className="text-sm font-medium">页首清洗结果</div>
          {pages.slice(0, 12).map((pageItem, index) => {
            const rawHeadLines = asRecordArray(pageItem.raw_head_lines);
            return (
              <div key={`${displayValue(pageItem.page)}-${index}`} className="rounded-[8px] border border-faint">
                <div className="border-b border-faint px-3 py-2 text-sm font-medium">P{displayValue(pageItem.page)}</div>
                <div className="divide-y divide-faint">
                  {rawHeadLines.slice(0, 12).map((line, lineIndex) => (
                    <div key={`${displayValue(line.line_id)}-${lineIndex}`} className="grid gap-2 px-3 py-2 text-xs lg:grid-cols-[120px_minmax(0,1fr)_minmax(0,1fr)]">
                      <div className="text-muted-foreground">{displayValue(line.line_id)} · rank {displayValue(line.title_rank)}</div>
                      <pre className="max-h-24 overflow-auto whitespace-pre-wrap rounded-[8px] bg-secondary p-2 leading-5">raw: {displayValue(line.raw_text)}</pre>
                      <pre className="max-h-24 overflow-auto whitespace-pre-wrap rounded-[8px] bg-secondary p-2 leading-5">title: {displayValue(line.title_text || line.plain_text)}</pre>
                    </div>
                  ))}
                </div>
              </div>
            );
          })}
        </div>
      ) : null}
    </div>
  );
}

function DocumentsPane({ documents, inventory }: { documents: Array<Record<string, unknown>>; inventory: Array<Record<string, unknown>> }) {
  return (
    <div className="space-y-4 p-4">
      <div>
        <div className="text-sm font-medium">识别出的文书</div>
        <p className="mt-1 text-xs text-muted-foreground">显示 0603 当前病历地图中的文书实例和文书类状态。</p>
      </div>
      {inventory.length > 0 ? (
        <div className="flex flex-wrap gap-2">
          {inventory.map((item, index) => (
            <Badge key={`${displayValue(item.label)}-${index}`} variant={displayValue(item.status) === "present" ? "success" : displayValue(item.status) === "uncertain" ? "warning" : "secondary"}>
              {displayValue(item.label)} · {displayValue(item.status)}
            </Badge>
          ))}
        </div>
      ) : null}
      {documents.length === 0 ? (
        <div className="rounded-[8px] border border-dashed border-faint px-4 py-8 text-center text-sm text-muted-foreground">暂无文书地图。</div>
      ) : (
        <div className="space-y-3">
          {documents.map((doc, index) => (
            <div key={displayValue(doc.doc_id) || `doc-${index}`} className="rounded-[8px] border border-faint bg-secondary px-4 py-3">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="outline">{displayValue(doc.doc_id) || `doc_${index + 1}`}</Badge>
                <span className="text-sm font-semibold">{displayValue(doc.doc_type || doc.label || doc.section_type)}</span>
                <Badge variant={displayValue(doc.status) === "uncertain" ? "warning" : "secondary"}>{displayValue(doc.status || doc.source)}</Badge>
                <span className="text-xs text-muted-foreground">{rangeText(doc.source_pages || doc.page_range || doc.pages)}</span>
              </div>
              <div className="mt-2 text-sm">{displayValue(doc.title || doc.instance_name)}</div>
              {doc.evidence_quote ? <p className="mt-2 text-xs leading-5 text-muted-foreground">quote：{displayValue(doc.evidence_quote)}</p> : null}
              {doc.uncertain_reason ? <p className="mt-2 text-xs leading-5 text-warning-fg">不稳原因：{displayValue(doc.uncertain_reason)}</p> : null}
              {doc.text_preview ? <pre className="mt-3 max-h-44 overflow-auto whitespace-pre-wrap rounded-[8px] bg-background p-3 text-xs leading-6">{displayValue(doc.text_preview)}</pre> : null}
            </div>
          ))}
        </div>
      )}
    </div>
  );
}

function FactGroup({ title, items }: { title: string; items: Array<Record<string, unknown>> }) {
  if (items.length === 0) return null;
  return (
    <div className="space-y-2">
      <div className="text-sm font-medium">{title}</div>
      <div className="space-y-2">
        {items.map((fact, index) => (
          <div key={`${displayValue(fact.fact_key || fact.key || fact.event_type)}-${index}`} className="rounded-[8px] border border-faint bg-secondary px-4 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant="outline">{displayValue(fact.fact_key || fact.key || fact.event_type || fact.type)}</Badge>
              {fact.validation_status || fact.status ? <Badge variant={displayValue(fact.validation_status || fact.status) === "validated" ? "success" : "warning"}>{displayValue(fact.validation_status || fact.status)}</Badge> : null}
              {fact.doc_id ? <span className="text-xs text-muted-foreground">{displayValue(fact.doc_id)}</span> : null}
            </div>
            <div className="mt-2 text-sm">{displayValue(fact.value ?? fact.fact_value ?? fact.time ?? fact.summary)}</div>
            {fact.quote || fact.evidence_quote ? <p className="mt-2 text-xs leading-5 text-muted-foreground">quote：{displayValue(fact.quote || fact.evidence_quote)}</p> : null}
            {fact.uncertain_reason ? <p className="mt-2 text-xs leading-5 text-warning-fg">不稳原因：{displayValue(fact.uncertain_reason)}</p> : null}
          </div>
        ))}
      </div>
    </div>
  );
}

function FactsPane({
  qcReadyFacts,
  extractedFacts,
  timeline,
  caseFeatures,
  possibleCaseFeatures,
}: {
  qcReadyFacts: Array<Record<string, unknown>>;
  extractedFacts: Array<Record<string, unknown>>;
  timeline: Array<Record<string, unknown>>;
  caseFeatures: Record<string, unknown>;
  possibleCaseFeatures: Record<string, unknown>;
}) {
  const hasFacts = qcReadyFacts.length > 0 || extractedFacts.length > 0 || timeline.length > 0;
  return (
    <div className="space-y-4 p-4">
      <div>
        <div className="text-sm font-medium">病历事实</div>
        <p className="mt-1 text-xs text-muted-foreground">显示 0603 后置事实层；这些事实用于减少逐项质控模型判断。</p>
      </div>
      <div className="grid gap-3 md:grid-cols-2">
        <pre className="max-h-52 overflow-auto whitespace-pre-wrap rounded-[8px] border border-faint bg-secondary p-3 text-xs leading-6">case_features{"\n"}{JSON.stringify(caseFeatures, null, 2)}</pre>
        <pre className="max-h-52 overflow-auto whitespace-pre-wrap rounded-[8px] border border-faint bg-secondary p-3 text-xs leading-6">possible_case_features{"\n"}{JSON.stringify(possibleCaseFeatures, null, 2)}</pre>
      </div>
      {hasFacts ? (
        <>
          <FactGroup title="qc_ready_facts" items={qcReadyFacts} />
          <FactGroup title="extracted_facts" items={extractedFacts} />
          <FactGroup title="timeline" items={timeline} />
        </>
      ) : (
        <div className="rounded-[8px] border border-dashed border-faint px-4 py-8 text-center text-sm text-muted-foreground">暂无病历事实。</div>
      )}
    </div>
  );
}

function ChartQc0603SkillRunDetailView({
  controls,
  detail,
  events,
  refreshing,
  onRefresh,
}: {
  controls: React.ReactNode;
  detail: SkillRunDetail;
  events: SkillRunProgressEvent[];
  refreshing: boolean;
  onRefresh: () => void;
}) {
  const result = chartQc0603Result(detail);
  const baseStatusMeta = getSkillRunStatusMeta(detail.status);
  const statusMeta = detail.error_stage === "provider_quota_exhausted" ? { ...baseStatusMeta, label: "已暂停" } : baseStatusMeta;
  const runInfoItems = [
    { label: "运行编号", value: detail.run_id, copyable: true },
    { label: "能力 ID", value: detail.primary_skill_id, copyable: true },
    { label: "结果 schema", value: detail.result_schema_version },
    { label: "运行类型", value: detail.runner_scope },
    { label: "创建时间", value: formatDateTime(detail.created_at) },
    { label: "耗时", value: formatDuration(detail.duration_ms) },
  ];

  return (
    <>
      <RunDetailHeader />
      <Main>
        {controls}
        <div className="mx-auto flex max-w-[1180px] flex-col gap-6">
          <Card>
            <CardHeader className="pb-4">
              <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="info">病历质控0603</Badge>
                    <Badge variant={statusMeta.badge}>{statusMeta.label}</Badge>
                  </div>
                  <div>
                    <CardTitle className="text-2xl">病历质控0603运行详情</CardTitle>
                    <p className="mt-1 text-sm text-muted-foreground">
                      当前结果来自 0603 独立链路，未使用 0519 的 insufficient 投影。
                    </p>
                  </div>
                </div>
                <Button variant="outline" onClick={onRefresh} disabled={refreshing}>
                  <RefreshCcw className="mr-2 h-4 w-4" />
                  {refreshing ? "刷新中…" : "刷新"}
                </Button>
              </div>
            </CardHeader>
            <CardContent className="space-y-6">
              {detail.error ? (
                <Alert variant="destructive">
                  <AlertDescription>{detail.error}</AlertDescription>
                </Alert>
              ) : null}
              <ChartQc0603RecognitionPanel runId={detail.run_id} onRefresh={onRefresh} />
              {result ? <ChartQc0603ResultPanel result={result} /> : <StructuredResultPreview value={detail.analysis_result} label="分析结果" />}
              <DebugInfoPanel title="运行信息" items={runInfoItems} />
              {events.length > 0 ? (
                <div className="space-y-3">
                  <div className="text-sm font-medium">运行事件</div>
                  <div className="space-y-2">
                    {events.map((event) => {
                      const eventStatusMeta = getSkillRunEventStatusMeta(event.status);
                      return (
                        <div key={event.event_id} className="rounded-[8px] border border-faint bg-secondary px-4 py-3">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge variant={eventStatusMeta.badge}>{eventStatusMeta.label}</Badge>
                            <span className="text-sm font-medium">{event.title}</span>
                          </div>
                          {event.summary ? <p className="mt-2 text-sm text-muted-foreground">{event.summary}</p> : null}
                        </div>
                      );
                    })}
                  </div>
                </div>
              ) : null}
            </CardContent>
          </Card>
        </div>
      </Main>
    </>
  );
}

function GeneralSkillRunDetailView({
  controls,
  detail,
  events,
  refreshing,
  onRefresh,
}: {
  controls: React.ReactNode;
  detail: SkillRunDetail;
  events: SkillRunProgressEvent[];
  refreshing: boolean;
  onRefresh: () => void;
}) {
  const analysisResult = getSkillRunAnalysisResult(detail);
  const output = analysisResult.output;
  const artifacts = getGeneralRunArtifacts(detail);
  const tableBatchReport = getSkillRunTableBatchReport(detail);
  const reportCapabilities = getSkillRunReportCapabilities(detail);
  const warnings = Array.isArray(analysisResult.warnings)
    ? analysisResult.warnings
    : [];
  const traceSummary = detail.trace && typeof detail.trace === "object" ? recordValue(detail.trace) : null;
  const baseStatusMeta = { ...getSkillRunStatusMeta(detail.status), ...(detail.status === "success" ? {label:"结果已保存"} : {}) };
  const statusMeta = detail.error_stage === "provider_quota_exhausted" ? { ...baseStatusMeta, label: "已暂停" } : baseStatusMeta;
  const hasStructuredOutput = output !== undefined && typeof output !== "string";
  const runInfoItems = [
    { label: "运行编号", value: detail.run_id, copyable: true },
    { label: "能力 ID", value: detail.primary_skill_id, copyable: true },
    { label: "能力范围", value: detail.skill_scope },
    { label: "能力类型", value: detail.capability_type },
    { label: "运行类型", value: detail.runner_scope },
    { label: "结果 schema", value: detail.result_schema_version },
    { label: "病例快照版本", value: detail.case_snapshot_version },
    { label: "轨迹版本", value: detail.trace_version },
  ];
  const rawInfoItems = [
    { label: "analysis_result", value: detail.analysis_result },
    { label: "derived_views", value: detail.derived_views },
    { label: "trace", value: detail.trace },
    { label: "workflow_trace", value: detail.workflow_trace },
  ];

  return (
    <>
      <RunDetailHeader />
      <Main>
        {controls}
        <div className="mx-auto flex max-w-[1180px] flex-col gap-6">
          <Card>
            <CardHeader className="pb-4">
              <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
                <div className="space-y-3">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="info">通用运行</Badge>
                    <Badge variant={statusMeta.badge}>{statusMeta.label}</Badge>
                  </div>
                  <div>
                    <CardTitle className="text-2xl">能力运行详情</CardTitle>
                    <p className="mt-1 text-sm text-muted-foreground">
                      查看本次运行的结果、产出文件和处理过程。
                    </p>
                  </div>
                </div>

                <Button variant="outline" onClick={onRefresh} disabled={refreshing}>
                  <RefreshCcw className="mr-2 h-4 w-4" />
                  {refreshing ? "刷新中…" : "刷新"}
                </Button>
              </div>
            </CardHeader>
            <CardContent className="space-y-6">
              <div className="grid gap-4 md:grid-cols-2 xl:grid-cols-4">
                <div className="rounded-2xl border border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="text-xs text-muted-foreground">运行类型</div>
                  <div className="mt-2 text-foreground">
                    {detail.runner_scope === "case" ? "病例工作流" : "通用运行"}
                  </div>
                </div>
                <div className="rounded-2xl border border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="text-xs text-muted-foreground">创建时间</div>
                  <div className="mt-2 text-foreground">{formatDateTime(detail.created_at)}</div>
                </div>
                <div className="rounded-2xl border border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="text-xs text-muted-foreground">结束时间</div>
                  <div className="mt-2 text-foreground">{formatDateTime(detail.ended_at)}</div>
                </div>
                <div className="rounded-2xl border border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="text-xs text-muted-foreground">耗时</div>
                  <div className="mt-2 text-foreground">{formatDuration(detail.duration_ms)}</div>
                </div>
              </div>

              {detail.error ? (
                <Alert variant="destructive">
                  <AlertDescription>
                    {detail.error_stage === "provider_quota_exhausted" ? "模型账号额度不足，已暂停，充值后可继续" : <>{detail.error_stage ? `错误阶段：${detail.error_stage}。` : null}{detail.error}</>}
                  </AlertDescription>
                </Alert>
              ) : null}

              {warnings.length > 0 ? (
                <div className="space-y-2">
                  <div className="text-sm font-medium">运行警告</div>
                  <div className="space-y-2">
                    {warnings.map((warning, index) => (
                      <Alert key={`general-warning-${index}`}>
                        <AlertDescription><RunWarningContent warning={warning} /></AlertDescription>
                      </Alert>
                    ))}
                  </div>
                </div>
              ) : null}

              {reportCapabilities.canShowTableBatchReport ? (
                <div className="space-y-2">
                  <div className="text-sm font-medium">表格批量报告</div>
                  <RunReportTableBatch report={tableBatchReport} runId={detail.run_id} />
                </div>
              ) : null}

              {artifacts.length > 0 ? (
                <div className="space-y-2">
                  <div className="text-sm font-medium">产出文件</div>
                  <div className="space-y-2">
                    {artifacts.map((artifact, index) => (
                      <div
                        key={`artifact-${index}`}
                        className="rounded-2xl border border-faint bg-secondary px-4 py-3 text-sm"
                      >
                        <div className="font-medium text-foreground">
                          {String(artifact.name || artifact.filename || `产物 ${index + 1}`)}
                        </div>
                        <div className="mt-1 text-xs text-muted-foreground">
                          文件已生成
                          {typeof artifact.size_bytes === "number"
                            ? ` · ${(Number(artifact.size_bytes) / 1024).toFixed(1)} KB`
                            : ""}
                        </div>
                        <RunArtifactDownload runId={detail.run_id} artifact={artifact} />
                      </div>
                    ))}
                  </div>
                </div>
              ) : null}

              {output !== undefined ? (
                <div className="space-y-2">
                  <div className="text-sm font-medium">输出结果</div>
                  {hasStructuredOutput ? (
                    <StructuredResultPreview value={output} />
                  ) : (
                    <pre className="max-h-[420px] overflow-auto whitespace-pre-wrap rounded-2xl border border-faint bg-secondary px-4 py-4 text-xs leading-6 text-muted-foreground">
                      {patientRecordReportText(userFacingRuntimeText(output))}
                    </pre>
                  )}
                  <AnswerSourcesWithPreview
                    grounding={detail.knowledge_grounding}
                    owner={skillRunKnowledgeSourceOwner(detail.run_id)}
                  />
                </div>
              ) : detail.analysis_result ? (
                <div className="space-y-2">
                  <div className="text-sm font-medium">分析结果</div>
                  <StructuredResultPreview value={detail.analysis_result} label="分析结果" />
                </div>
              ) : null}

              {detail.platform_context ? <PlatformContextSection context={detail.platform_context} /> : null}

              {detail.workflow_trace && detail.workflow_trace.length > 0 ? (
                <WorkflowTracePanel trace={detail.workflow_trace} mode="detail" defaultOpen={false} />
              ) : null}

              {traceSummary && traceSummary.total_llm_calls != null ? (
                <div className="rounded-2xl border border-faint bg-secondary px-4 py-4 text-sm">
                  <div className="font-medium text-foreground">处理过程概览</div>
                  <p className="mt-2 text-muted-foreground">
                    系统记录了 {Array.isArray(traceSummary.steps) ? traceSummary.steps.length : 0} 个处理步骤。
                  </p>
                </div>
              ) : null}

              <DebugInfoPanel title="运行信息" items={runInfoItems} />
              <DebugInfoPanel
                title="原始数据"
                description="结构化结果、轨迹和调试数据默认收起，需要核查时再展开。"
                rawItems={rawInfoItems}
              />

              <div className="space-y-3">
                <div className="flex items-center justify-between gap-3">
                  <div className="text-sm font-medium">运行事件</div>
                  <span className="text-xs text-muted-foreground">{events.length} 条</span>
                </div>
                {events.length > 0 ? (
                  <div className="space-y-3">
                    {events.map((event) => {
                      const eventStatusMeta = getSkillRunEventStatusMeta(event.status);
                      return (
                      <div
                        key={event.event_id}
                        className="rounded-2xl border border-faint bg-secondary px-4 py-3"
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge variant={eventStatusMeta.badge}>
                            {eventStatusMeta.label}
                          </Badge>
                          <span className="text-sm font-medium">{event.title}</span>
                        </div>
                        {event.summary ? (
                          <p className="mt-2 text-sm leading-6 text-muted-foreground">{event.summary}</p>
                        ) : null}
                        {event.created_at ? (
                          <p className="mt-2 text-xs text-muted-foreground">{formatDateTime(event.created_at)}</p>
                        ) : null}
                      </div>
                      );
                    })}
                  </div>
                ) : (
                  <div className="rounded-2xl border border-dashed border-faint px-4 py-6 text-sm text-muted-foreground">
                    暂无运行事件。
                  </div>
                )}
              </div>
            </CardContent>
          </Card>
        </div>
      </Main>
    </>
  );
}

function GeneralRunWorkbenchView({
  controls,
  detail,
  events,
  refreshing,
  onRefresh,
  technicalAccess,
  eventCount,
}: {
  controls: React.ReactNode;
  detail: SkillRunDetail;
  events: SkillRunProgressEvent[];
  refreshing: boolean;
  onRefresh: () => void;
  technicalAccess: boolean;
  eventCount: number;
}) {
  const baseStatusMeta = { ...getSkillRunStatusMeta(detail.status), ...(detail.status === "success" ? {label:"结果已保存"} : {}) };
  const statusMeta = detail.error_stage === "provider_quota_exhausted" ? { ...baseStatusMeta, label: "已暂停" } : baseStatusMeta;
  const capabilityType = String(detail.capability_type || "").toLowerCase();
  const isWorkflow = detail.ability_kind === "workflow" || capabilityType.includes("workflow") || capabilityType.includes("flow");
  const statusSummary = detail.error
    ? "本次运行未完成"
    : isTerminalSkillRunStatus(detail.status)
      ? "结果已生成"
      : "正在处理，请稍候";

  return (
    <>
      <RunDetailHeader />
      <Main>
        {controls}
        <div className="mx-auto max-w-[1180px]">
          <RunWorkbenchShell
            title={isWorkflow ? "工作流运行" : "能力运行"}
            description={isWorkflow
              ? "工作流可以独立接收输入、执行处理并产出结果。"
              : "查看本次运行的输入处理结果与可解释执行记录。"}
            abilityLabel={isWorkflow ? "工作流" : "Skill"}
            statusLabel={statusMeta.label}
            statusBadge={statusMeta.badge}
            statusSummary={statusSummary}
            runId={detail.run_id}
            durationLabel={formatDuration(detail.duration_ms)}
            onRefresh={onRefresh}
            refreshing={refreshing}
            workspace={<RunResultRenderer detail={detail} />}
            records={(
              <RunExecutionLog
                runId={detail.run_id}
                events={events}
                runStatus={detail.status}
                eventCount={eventCount}
                technicalAccess={technicalAccess}
              />
            )}
          />
        </div>
      </Main>
    </>
  );
}

export function SkillRunDetailPage({ runId }: SkillRunDetailPageProps): JSX.Element {
  const [detail, setDetail] = useState<SkillRunDetail | null>(null);
  const [events, setEvents] = useState<SkillRunProgressEvent[]>([]);
  const [eventCount, setEventCount] = useState(0);
  const [technicalAccess, setTechnicalAccess] = useState(false);
  const [executionViewEnabled, setExecutionViewEnabled] = useState(false);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const load = useCallback(async (silent = false) => {
    if (silent) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    setError(null);
    try {
      const [detailResult, progressResult] = await Promise.all([
        getUnifiedSkillRunDetail(runId),
        getUnifiedSkillRunProgress(runId),
      ]);
      setDetail(detailResult);
      setEvents(progressResult.events || []);
      setEventCount(progressResult.event_count || 0);
      setTechnicalAccess(Boolean(progressResult.technical_access));
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载运行详情失败");
    } finally {
      if (silent) {
        setRefreshing(false);
      } else {
        setLoading(false);
      }
    }
  }, [runId]);

  useEffect(() => {
    void load(false);
  }, [load]);

  useEffect(() => {
    let cancelled = false;
    void getFeatureFlagsResult().then((result) => {
      if (!cancelled) setExecutionViewEnabled(Boolean(result.flags.execution_view_v1));
    });
    return () => {
      cancelled = true;
    };
  }, []);

  useEffect(() => {
    const shouldPoll =
      detail &&
      !isTerminalSkillRunStatus(detail.status) &&
      (detail.runner_scope === "general" || (detail.runner_scope === "case" && chartQc0603Result(detail)));
    if (!shouldPoll) {
      return;
    }
    const timer = window.setInterval(() => {
      void load(true);
    }, 4000);
    return () => window.clearInterval(timer);
  }, [detail, load]);

  const caseRetryHref = useCallback((nextRunId: string) => skillRunDetailHref(nextRunId, new URLSearchParams(window.location.search).get("returnTo") || new URLSearchParams(window.location.search).get("return_to") || "/skill-runs"), []);
  const caseBreadcrumbs = useMemo(() => runBreadcrumbs(), []);

  if (loading) {
    return (
      <>
        <RunDetailHeader />
        <Main>
          <div className="space-y-4">
            <Skeleton className="h-28 w-full rounded-[12px]" />
            <Skeleton className="h-[720px] w-full rounded-[12px]" />
          </div>
        </Main>
      </>
    );
  }

  if (error || !detail) {
    return (
      <>
        <RunDetailHeader />
        <Main>
          <Alert variant="destructive">
            <AlertDescription>{error || "运行详情加载失败"}</AlertDescription>
          </Alert>
        </Main>
      </>
    );
  }

  const controls = <RunControls runId={runId} status={detail.status} onRefresh={() => void load(true)} />;
  const chartQc0603 = chartQc0603Result(detail);
  if (detail.runner_scope === "case" && chartQc0603) {
    return (
      <ChartQc0603SkillRunDetailView
        controls={controls}
        detail={detail}
        events={events}
        refreshing={refreshing}
        onRefresh={() => {
          void load(true);
        }}
      />
    );
  }

  if (detail.runner_scope === "case") {
    return (
      <ReviewDetailPageView
        runControls={controls}
        runId={runId}
        breadcrumbs={caseBreadcrumbs}
        buildRetryHref={caseRetryHref}
      />
    );
  }

  const analysis = getSkillRunAnalysisResult(detail);
  const tableReview = ['ppi_table_review/v1','user_table_review/v1'].includes(String((analysis.table_review_summary as Record<string, unknown> | undefined)?.kind || ''));
  const batchCheck = (analysis.batch_check_summary as Record<string, unknown> | undefined)?.kind === 'encounter_batch_summary_v1';
  // Dedicated summaries are required result views even when the execution UI is disabled.
  if (executionViewEnabled || tableReview || batchCheck) {
    return (
      <GeneralRunWorkbenchView
        controls={controls}
        detail={detail}
        events={events}
        refreshing={refreshing}
        technicalAccess={technicalAccess}
        eventCount={eventCount}
        onRefresh={() => {
          void load(true);
        }}
      />
    );
  }

  return (
    <GeneralSkillRunDetailView
        controls={controls}
      detail={detail}
      events={events}
      refreshing={refreshing}
      onRefresh={() => {
        void load(true);
      }}
    />
  );
}

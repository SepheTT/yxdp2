"use client";

import { DiagnosticSupplementTrace, DiagnosticSupplementProvider } from "@/components/library/text-supplement/DiagnosticSupplementTrace";
import { ingestStageBadge, type DocumentIngestLike } from "@/lib/document-availability";

import { useCallback, useEffect, useRef, useState } from "react";
import {
  AlertTriangle,
  Download,
  FileText,
  Loader2,
} from "lucide-react";
import { toast } from "sonner";

import {
  type KbChunkItem,
  type KbChunksResponse,
  type KbRetrievalDiagnostics,
  type KbRetrievalDiagnosticsView,
  type KbRetrievalPreview,
  downloadKbDocument,
  getKbDocumentChunks,
  getKbRetrievalDiagnostics,
  previewKbRetrieval,
} from "@/lib/api";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import {
  Sheet,
  SheetContent,
  SheetDescription,
  SheetHeader,
  SheetTitle,
} from "@/components/ui/sheet";
import { classifyChunkContent } from "./classifyChunkContent";

const PARSE_STRATEGY_LABELS: Record<string, string> = {
  fast: "Fast",
  vlm_ocr: "选择性 OCR",
  force_vlm_ocr: "强制全页 OCR",
  mineru_table_first: "MinerU 精确解析（表格优先）",
};

// ─── Chunk renderer ──────────────────────────────────────────────────

const IMAGE_PLACEHOLDER_TEXT = "[图片片段，当前未识别出文本]";

function sanitizeChunkPreviewText(text: string): string {
  if (!text) return "";

  const sanitized = text
    .replace(/!\[[^\]]*\]\([^)]+\)/g, IMAGE_PLACEHOLDER_TEXT)
    .replace(/\[(?:image|Image)\s*\d+\]\([^)]+\)/g, IMAGE_PLACEHOLDER_TEXT)
    .replace(/\[(?:image|Image)\s*\d+\]/g, IMAGE_PLACEHOLDER_TEXT)
    .replace(
      new RegExp(`${IMAGE_PLACEHOLDER_TEXT.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")}(?:\\s*${IMAGE_PLACEHOLDER_TEXT.replace(/[.*+?^${}()|[\]\\]/g, "\\$&")})+`, "g"),
      IMAGE_PLACEHOLDER_TEXT,
    );

  return sanitized;
}

function ChunkRenderer({ chunk }: { chunk: KbChunkItem }) {
  const contentType = classifyChunkContent(chunk.chunk_text);
  const displayText =
    contentType === "html"
      ? chunk.chunk_text
      : sanitizeChunkPreviewText(chunk.chunk_text);

  if (contentType === "mixed") {
    return (
      <pre className="whitespace-pre-wrap break-words rounded bg-secondary p-3 text-xs leading-relaxed font-mono">
        {displayText}
      </pre>
    );
  }

  if (contentType === "html") {
    return <HtmlIframeRenderer html={chunk.chunk_text} />;
  }

  // markdown or text → MarkdownRenderer
  return (
    <MarkdownRenderer
      content={displayText}
      className="prose prose-sm max-w-none text-sm"
    />
  );
}

function HtmlIframeRenderer({ html }: { html: string }) {
  const [error, setError] = useState(false);
  const iframeRef = useRef<HTMLIFrameElement>(null);

  const srcdoc = `<!DOCTYPE html><html><head>
<meta http-equiv="Content-Security-Policy"
      content="default-src 'none'; style-src 'unsafe-inline'; img-src data: blob:;">
<style>body{font-family:sans-serif;font-size:13px;margin:8px;line-height:1.6}
table{border-collapse:collapse;width:100%} td,th{border:1px solid #ddd;padding:4px 8px}</style>
</head><body>${html}</body></html>`;

  if (error) {
    return (
      <pre className="whitespace-pre-wrap break-words rounded bg-secondary p-3 text-xs leading-relaxed font-mono">
        {html}
      </pre>
    );
  }

  return (
    <iframe
      ref={iframeRef}
      sandbox=""
      srcDoc={srcdoc}
      className="w-full rounded border border-faint"
      style={{ height: "200px", overflow: "auto" }}
      title="HTML chunk preview"
      onError={() => setError(true)}
    />
  );
}

// ─── Status banner ───────────────────────────────────────────────────

function StatusBanner({ data }: { data: KbChunksResponse }) {
  const { parse_status, index_status, last_parse_error_text, stale } = data;

  return (
    <div className="space-y-2">
      {parse_status === "running" && (
        <div className="flex items-center gap-2 rounded-lg border border-info-border bg-info-bg px-3 py-2 text-xs text-info-fg">
          <Loader2 className="h-3.5 w-3.5 animate-spin" />
          正在解析中...
        </div>
      )}
      {parse_status === "pending" && (
        <div className="flex items-center gap-2 rounded-lg border border-faint bg-secondary px-3 py-2 text-xs text-muted-foreground">
          <FileText className="h-3.5 w-3.5" />
          等待解析
        </div>
      )}
      {parse_status === "failed" && (
        <div className="space-y-1 rounded-lg border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg">
          <div className="flex items-center gap-2 font-medium">
            <AlertTriangle className="h-3.5 w-3.5" />
            解析失败
          </div>
          {last_parse_error_text ? (
            <p className="pl-5 text-danger-fg">{last_parse_error_text}</p>
          ) : null}
        </div>
      )}
      {stale && (
        <div className="flex items-center gap-2 rounded-lg border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
          <AlertTriangle className="h-3.5 w-3.5" />
          当前显示的内容可能不是最新解析结果
        </div>
      )}
      {parse_status === "success" && index_status !== "success" && (
        <div className="flex items-center gap-2 rounded-lg border border-faint bg-secondary px-3 py-2 text-xs text-muted-foreground">
          索引未完成，不影响预览
        </div>
      )}
    </div>
  );
}

// ─── Page separator ──────────────────────────────────────────────────

function PageSeparator({ pageNo }: { pageNo: number }) {
  return (
    <div className="flex items-center gap-3 py-1">
      <div className="h-px flex-1 bg-border-faint" />
      <span className="text-[10px] font-medium tracking-wider text-muted-foreground">
        Page {pageNo}
      </span>
      <div className="h-px flex-1 bg-border-faint" />
    </div>
  );
}

// ─── Main drawer component ───────────────────────────────────────────

type KbPreviewDrawerProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  docId: string | null;
  document?: DocumentIngestLike;
  referenceSource?: boolean;
};

export function KbPreviewDrawer({ open, onOpenChange, docId, document, referenceSource = false }: KbPreviewDrawerProps) {
  return (
    <Sheet open={open} onOpenChange={onOpenChange}>
      <SheetContent side="right" className="!w-full !max-w-2xl overflow-y-auto">
        {/* key={docId} resets all inner state on doc switch without
            touching SheetContent / its Portal — no stale-content frame. */}
        {docId ? (
          <KbPreviewDrawerInner key={docId} docId={docId} document={document} referenceSource={referenceSource} />
        ) : (
          <SheetHeader>
            <SheetTitle>文档预览</SheetTitle>
          </SheetHeader>
        )}
      </SheetContent>
    </Sheet>
  );
}

function KbPreviewDrawerInner({ docId, document, referenceSource }: { docId: string; document?: DocumentIngestLike; referenceSource: boolean }) {
  const [activeTab, setActiveTab] = useState("overview");
  const [loading, setLoading] = useState(false);
  const [loadingMore, setLoadingMore] = useState(false);
  const [data, setData] = useState<KbChunksResponse | null>(null);
  const [allChunks, setAllChunks] = useState<KbChunkItem[]>([]);
  const [currentPage, setCurrentPage] = useState(1);
  const [downloading, setDownloading] = useState(false);
  const [diagnostics, setDiagnostics] = useState<Partial<Record<KbRetrievalDiagnosticsView, KbRetrievalDiagnostics>>>({});
  const [diagnosticsError, setDiagnosticsError] = useState<string | null>(null);
  const [query, setQuery] = useState("");
  const [preview, setPreview] = useState<KbRetrievalPreview | null>(null);
  const [previewing, setPreviewing] = useState(false);

  // Monotonically increasing token — guards against stale responses when
  // re-opening the same doc while a prior request is still in flight.
  const requestIdRef = useRef(0);

  const loadChunks = useCallback(
    async (page: number, append: boolean, token: number) => {
      if (append) {
        setLoadingMore(true);
      } else {
        setLoading(true);
      }
      try {
        const result = await getKbDocumentChunks(docId, page, 50, referenceSource);
        if (requestIdRef.current !== token) return;
        setData(result);
        setAllChunks((prev) => (append ? [...prev, ...result.chunks] : result.chunks));
        setCurrentPage(page);
      } catch (err) {
        if (requestIdRef.current !== token) return;
        toast.error(err instanceof Error ? err.message : "加载失败");
      } finally {
        if (requestIdRef.current === token) {
          setLoading(false);
          setLoadingMore(false);
        }
      }
    },
    [docId, referenceSource],
  );

  const loadDiagnostics = useCallback(async (
    view: KbRetrievalDiagnosticsView,
    cursor: string | null = null,
    append = false,
  ) => {
    const token = ++requestIdRef.current;
    append ? setLoadingMore(true) : setLoading(true);
    setDiagnosticsError(null);
    try {
      const result = await getKbRetrievalDiagnostics(docId, { view, cursor, limit: 50, referenceSource });
      if (requestIdRef.current !== token) return;
      setDiagnostics((previous) => {
        const existing = previous[view];
        return {
          ...previous,
          [view]: append && existing ? {
            ...result,
            items: [...(existing.items || []), ...(result.items || [])],
          } : result,
        };
      });
    } catch (err) {
      if (requestIdRef.current !== token) return;
      setDiagnosticsError(err instanceof Error ? err.message : "加载检索诊断失败");
    } finally {
      if (requestIdRef.current === token) {
        setLoading(false);
        setLoadingMore(false);
      }
    }
  }, [docId, referenceSource]);

  useEffect(() => {
    void loadDiagnostics("summary");
    return () => { requestIdRef.current = -1; };
  }, [loadDiagnostics]);

  const changeTab = (value: string) => {
    setActiveTab(value);
    if (["children", "parents", "excluded"].includes(value) && !diagnostics[value as KbRetrievalDiagnosticsView]) {
      void loadDiagnostics(value as KbRetrievalDiagnosticsView);
    }
    if (value === "raw" && !data) {
      const token = ++requestIdRef.current;
      void loadChunks(1, false, token);
    }
  };

  async function handleDownload() {
    setDownloading(true);
    try {
      await downloadKbDocument(docId, referenceSource);
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "下载失败");
    } finally {
      setDownloading(false);
    }
  }

  async function handlePreview() {
    const normalized = query.trim();
    if (!normalized) return;
    setPreviewing(true);
    setPreview(null);
    try {
      setPreview(await previewKbRetrieval(docId, normalized, 12, referenceSource));
    } catch (err) {
      toast.error(err instanceof Error ? err.message : "检索预览失败");
    } finally {
      setPreviewing(false);
    }
  }

  // Track page_no across chunks for page separators
  let lastPageNo: number | null | undefined = undefined;

  const summary = diagnostics.summary;
  return (
    <>
      <SheetHeader>
        <SheetTitle className="flex items-center gap-2">
          <FileText className="h-4 w-4 text-muted-foreground" />
          <span className="truncate">{summary?.doc_title || data?.doc_title || "检索诊断"}</span>
        </SheetTitle>
        <SheetDescription>
          {document && ingestStageBadge(document).state === "processing" ? (
            <span className="block tabular-nums" data-testid="kb-preview-parse-progress" aria-live="polite">
              {ingestStageBadge(document).label}
            </span>
          ) : null}
          <span className="flex flex-wrap items-center gap-2">
              {summary ? <Badge variant="secondary" className="text-[10px]">活动投影 {summary.projection_id}</Badge> : null}
              {data?.parse_strategy ? <Badge variant="outline" className="text-[10px]">{PARSE_STRATEGY_LABELS[data.parse_strategy] || data.parse_strategy}</Badge> : null}
              <Button
                variant="ghost"
                size="sm"
                className="ml-auto h-7 text-xs"
                disabled={downloading}
                onClick={() => void handleDownload()}
              >
                {downloading ? (
                  <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                ) : (
                  <Download className="mr-1 h-3 w-3" />
                )}
                下载原文件
              </Button>
            </span>
        </SheetDescription>
      </SheetHeader>

      <div className="space-y-3 px-4 pb-6">
        <div className="flex w-full justify-start gap-1 overflow-x-auto rounded-md border border-faint bg-secondary p-1" role="tablist">
          {([['overview', '概览'], ['children', '检索切片'], ['parents', '父级上下文'], ['excluded', '排除项'], ['preview', '检索预览'], ['raw', '旧切片']] as const).map(([value, label]) => <Button key={value} role="tab" aria-selected={activeTab === value} variant={activeTab === value ? "secondary" : "ghost"} size="sm" className="shrink-0" onClick={() => changeTab(value)}>{label}</Button>)}
        </div>
          {activeTab === "overview" ? <div className="space-y-3" role="tabpanel">
            {loading && !summary ? <DiagnosticLoading /> : null}
            {diagnosticsError ? <DiagnosticError message={diagnosticsError} /> : null}
            {summary ? <DiagnosticsSummary value={summary} /> : null}
          </div> : null}
          {(["children", "parents", "excluded"] as KbRetrievalDiagnosticsView[]).map((view) => {
            const value = diagnostics[view];
            return activeTab === view ? <div key={view} className="space-y-3" role="tabpanel">{loading && !value ? <DiagnosticLoading /> : null}{diagnosticsError ? <DiagnosticError message={diagnosticsError} /> : null}{value ? <DiagnosticsList view={view} value={value} /> : null}{value?.next_cursor ? <Button variant="outline" className="w-full" disabled={loadingMore} onClick={() => void loadDiagnostics(view, value.next_cursor, true)}>{loadingMore ? <Loader2 className="mr-2 h-3 w-3 animate-spin" /> : null}加载更多</Button> : null}</div> : null;
          })}
          {activeTab === "preview" ? <div className="space-y-3" role="tabpanel">
            <div className="rounded-lg border border-faint bg-secondary/40 px-3 py-2 text-xs text-muted-foreground">输入问题后才执行真实检索；只展示候选、父级上下文、预算和限制，不调用回答模型。</div>
            <div className="flex gap-2"><Input value={query} onChange={(event) => setQuery(event.target.value)} placeholder="例如：1.2.1 的用药原则是什么？" onKeyDown={(event) => { if (event.key === "Enter") void handlePreview(); }} /><Button disabled={previewing || !query.trim()} onClick={() => void handlePreview()}>{previewing ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : null}执行检索</Button></div>
            {preview ? <RetrievalPreview value={preview} /> : null}
          </div> : null}
          {activeTab === "raw" ? <div className="space-y-3" role="tabpanel">
            <div className="rounded-lg border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">兼容旧管理入口，仅展示活动 kb_chunks；请以“检索切片 / 父级上下文 / 排除项”为当前 vNext 投影准据。</div>
            {loading && !data ? <DiagnosticLoading /> : null}
            {data ? <StatusBanner data={data} /> : null}
            {data && allChunks.length === 0 && data.parse_status !== "running" ? <div className="flex flex-col items-center gap-2 py-12 text-center text-muted-foreground"><FileText className="h-8 w-8" /><p className="text-sm">暂无解析内容</p></div> : null}
            {allChunks.map((chunk, idx) => {
              const showPageSep =
                chunk.page_no != null && chunk.page_no !== lastPageNo;
              lastPageNo = chunk.page_no;
              return (
                <div key={`${chunk.chunk_order}-${idx}`}>
                  {showPageSep && <PageSeparator pageNo={chunk.page_no!} />}
                  <div className="rounded-lg border border-faint bg-card p-3">
                    <ChunkRenderer chunk={chunk} />
                  </div>
                </div>
              );
            })}
            {data?.has_more && (
              <div className="flex justify-center pt-2">
                <Button
                  variant="outline"
                  size="sm"
                  disabled={loadingMore}
                  onClick={() => void loadChunks(currentPage + 1, true, requestIdRef.current)}
                >
                  {loadingMore ? (
                    <Loader2 className="mr-2 h-3 w-3 animate-spin" />
                  ) : null}
                  加载更多
                </Button>
              </div>
            )}
          </div> : null}
      </div>
    </>
  );
}

function DiagnosticLoading() {
  return <div className="flex items-center justify-center py-12"><Loader2 className="h-6 w-6 animate-spin text-muted-foreground" /></div>;
}

function DiagnosticError({ message }: { message: string }) {
  return <div className="flex items-center gap-2 rounded-lg border border-danger-border bg-danger-bg px-3 py-2 text-xs text-danger-fg"><AlertTriangle className="h-3.5 w-3.5" />{message}</div>;
}

function metric(value: unknown): string {
  return typeof value === "number" ? (value >= 0 && value <= 1 ? `${Math.round(value * 100)}%` : String(value)) : String(value ?? "—");
}

function DiagnosticsSummary({ value }: { value: KbRetrievalDiagnostics }) {
  const structure = value.metrics?.structure || {};
  const projection = value.metrics?.projection || {};
  return <div className="space-y-3"><div className="grid gap-2 sm:grid-cols-3"><SummaryCard label="结构覆盖" value={metric(structure.structure_resolved_coverage ?? structure.resolved_unit_ratio ?? structure.structure_coverage_ratio)} /><SummaryCard label="检索切片" value={metric(projection.child_count ?? value.parity?.local_count)} /><SummaryCard label="父级上下文" value={metric(projection.parent_count)} /></div><div className="rounded-lg border border-faint bg-card p-3 text-xs"><p className="font-medium">索引一致性：{value.parity?.status || "未知"}</p><p className="mt-1 text-muted-foreground">Local {value.parity?.local_count ?? "—"} · PG {value.parity?.pg_count ?? "—"} · Qdrant {value.parity?.qdrant_count ?? "—"}</p><p className="mt-2 text-muted-foreground">IR {value.parse_run_id} · 标注 {value.annotation_id} · 投影 {value.projection_id}</p><p className="mt-1 text-muted-foreground">规则 {value.schema_versions.ruleset || "未知"}</p></div></div>;
}

function SummaryCard({ label, value }: { label: string; value: string }) {
  return <div className="rounded-lg border border-faint bg-card p-3"><p className="text-xs text-muted-foreground">{label}</p><p className="mt-1 text-lg font-semibold">{value}</p></div>;
}

function DiagnosticsList({ view, value }: { view: KbRetrievalDiagnosticsView; value: KbRetrievalDiagnostics }) {
  if (!value.items?.length) return <div className="py-12 text-center text-sm text-muted-foreground">当前没有项目。</div>;
  return (
    <DiagnosticSupplementProvider doc={value.source_document_id||""} pair={{parse_run_id:value.parse_run_id,projection_id:value.projection_id}}><div className="space-y-2">
      {value.items.map((item, index) => (
        <div
          key={String(item.chunk_id || item.semantic_parent_id || item.source_unit_id || index)}
          className="rounded-lg border border-faint bg-card p-3 text-xs"
        >
          <div className="flex flex-wrap gap-1.5">
            <Badge variant="outline">
              {view === "children"
                ? `切片 ${String(item.chunk_order ?? index + 1)}`
                : view === "parents"
                  ? "父级上下文"
                  : "不进入检索"}
            </Badge>
            {value.source_document_id &&
            item.page_no &&
            ((item.source_ref as { block_id?: string } | undefined)?.block_id || item.unit_id) ? (
              <DiagnosticSupplementTrace
                doc={value.source_document_id}
                page={Number(item.page_no)}
                pair={{ parse_run_id: value.parse_run_id, projection_id: value.projection_id }}
                block={String(
                  (item.source_ref as { block_id?: string } | undefined)?.block_id || item.unit_id,
                )}
              />
            ) : null}
            {item.page_no != null ? (
              <Badge variant="secondary">第 {String(item.page_no)} 页</Badge>
            ) : null}
            {item.resolution_status ? (
              <Badge variant={item.resolution_status === "resolved" ? "success" : "warning"}>
                {String(item.resolution_status)}
              </Badge>
            ) : null}
          </div>
          {Array.isArray(item.section_path) ? (
            <p className="mt-2 text-muted-foreground">
              {item.section_path.map(String).join(" › ")}
            </p>
          ) : null}
          {item.evidence_text ? (
            <p className="mt-2 whitespace-pre-wrap text-sm leading-relaxed">
              {value.source_document_id &&
              ((item.source_ref as { block_id?: string } | undefined)?.block_id || item.unit_id) ? (
                <DiagnosticSupplementTrace
                  doc={value.source_document_id}
                  page={Number(item.page_no)}
                  pair={{ parse_run_id: value.parse_run_id, projection_id: value.projection_id }}
                  block={String(
                    (item.source_ref as { block_id?: string } | undefined)?.block_id ||
                      item.unit_id,
                  )}
                  text={String(item.evidence_text)}
                  sourceStart={Number(
                    (item.source_ref as { char_start?: number } | undefined)?.char_start || 0,
                  )}
                />
              ) : (
                String(item.evidence_text)
              )}
            </p>
          ) : null}
          {item.search_context ? (
            <p className="mt-2 rounded bg-secondary/50 p-2 text-muted-foreground">
              检索上下文：{String(item.search_context)}
            </p>
          ) : null}
          {item.child_chunk_ids ? (
            <p className="mt-2 text-muted-foreground">
              包含切片：{(item.child_chunk_ids as unknown[]).map(String).join("、")}
            </p>
          ) : null}
          {item.reason ? <p className="mt-2 text-warning-fg">原因：{String(item.reason)}</p> : null}
        </div>
      ))}
    </div></DiagnosticSupplementProvider>
  );
}

function RetrievalPreview({ value }: { value: KbRetrievalPreview }) {
  return <div className="space-y-3"><div className="flex flex-wrap gap-1.5"><Badge variant="outline">候选预算 {value.candidate_budget}</Badge><Badge variant="outline">展示 {value.candidates.length}/{value.total_candidates}</Badge><Badge variant={value.semantic_enabled ? "success" : "warning"}>语义检索 {value.query_embedding_status}</Badge><Badge variant="outline">上下文预算 {value.context_token_budget}</Badge></div>{value.limitations.length ? <p className="rounded border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">限制：{value.limitations.join("、")}</p> : null}<DiagnosticsList view="children" value={{ ...({} as KbRetrievalDiagnostics), items: value.candidates, next_cursor: null }} />{value.parents.length ? <div><p className="mb-2 text-xs font-medium">父级上下文（不是证据）</p><DiagnosticsList view="parents" value={{ ...({} as KbRetrievalDiagnostics), items: value.parents, next_cursor: null }} /></div> : null}<details className="rounded-lg border border-faint bg-card p-3 text-xs"><summary className="cursor-pointer font-medium">检索 trace</summary><pre className="mt-2 overflow-x-auto whitespace-pre-wrap text-muted-foreground">{JSON.stringify(value.trace, null, 2)}</pre></details></div>;
}

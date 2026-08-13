"use client";

import { useCallback, useEffect, useMemo, useState } from "react";
import { usePathname, useRouter, useSearchParams } from "next/navigation";
import {
  AlertTriangle,
  Database,
  Eye,
  FileText,
  Layers,
  LinkIcon,
  Lock,
  RefreshCcw,
  Search,
  ShieldCheck,
} from "lucide-react";
import {
  type CaseProcessingDocumentSectionsResponse,
  type CaseProcessingEvidenceResponse,
  type CaseProcessingPagesResponse,
  type CaseProcessingStructuredFactsResponse,
  type CaseProcessingSummary,
  getCaseProcessingDocumentSections,
  getCaseProcessingEvidence,
  getCaseProcessingPages,
  getCaseProcessingStructuredFacts,
  getCaseProcessingSummary,
} from "@/lib/api";
import { cn } from "@/lib/utils";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardDescription, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Skeleton } from "@/components/ui/skeleton";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";
import { Tabs, TabsContent, TabsList, TabsTrigger } from "@/components/ui/tabs";

type CaseProcessingInspectorProps = {
  runId: string;
  onRefresh?: () => void;
};

type ProcessingTab = "pages" | "sections" | "facts" | "evidence";
type EvidenceFinding = CaseProcessingEvidenceResponse["items"][number];

const PROCESSING_TABS = new Set<ProcessingTab>(["pages", "sections", "facts", "evidence"]);

const STATUS_LABEL: Record<string, string> = {
  not_started: "未开始",
  pending: "处理中",
  ready_empty: "无数据",
  ready: "已就绪",
  ready_partial: "部分就绪",
  failed: "失败",
  not_applicable: "不适用",
};

const STATUS_BADGE: Record<string, "default" | "secondary" | "outline" | "destructive" | "warning" | "success"> = {
  not_started: "outline",
  pending: "warning",
  ready_empty: "secondary",
  ready: "success",
  ready_partial: "warning",
  failed: "destructive",
  not_applicable: "outline",
};

function statusLabel(value?: string | null): string {
  return STATUS_LABEL[String(value || "")] || String(value || "-");
}

function statusBadge(value?: string | null) {
  return STATUS_BADGE[String(value || "")] || "outline";
}

function formatBytes(value?: number | null): string {
  if (value == null) return "-";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / 1024 / 1024).toFixed(1)} MB`;
}

function formatJson(value: unknown): string {
  try {
    return JSON.stringify(value ?? null, null, 2);
  } catch {
    return String(value ?? "");
  }
}

function asPage(value: string | null): number {
  const parsed = Number.parseInt(value || "1", 10);
  return Number.isFinite(parsed) && parsed > 0 ? parsed : 1;
}

function activeProcessingTab(value: string | null): ProcessingTab {
  return PROCESSING_TABS.has(value as ProcessingTab) ? (value as ProcessingTab) : "pages";
}

function asRecord(value: unknown): Record<string, unknown> {
  return value && typeof value === "object" && !Array.isArray(value) ? (value as Record<string, unknown>) : {};
}

function reasonText(value: unknown): string | null {
  if (typeof value === "string") {
    const text = value.trim();
    return text || null;
  }
  if (Array.isArray(value)) {
    const parts = value.map((item) => reasonText(item)).filter(Boolean);
    return parts.length ? parts.join("；") : null;
  }
  if (value && typeof value === "object") {
    try {
      return JSON.stringify(value);
    } catch {
      return null;
    }
  }
  if (value == null) return null;
  return String(value);
}

function pickReason(payload: Record<string, unknown>, keys: string[]): string | null {
  for (const key of keys) {
    const text = reasonText(payload[key]);
    if (text) return text;
  }
  return null;
}

function noEvidenceCopy(finding: EvidenceFinding): { title: string; description: string } {
  const payload = asRecord(finding.payload);
  const findingType = String(finding.finding_type || "").toLowerCase();
  const evidenceStatus = String(finding.evidence_status || "").toLowerCase();
  const isInsufficient = findingType === "insufficient" || findingType === "insufficient_info";
  if (finding.blocked || evidenceStatus === "blocked") {
    const reason = pickReason(payload, ["blocked_reason", "block_reason", "guardrail_reason", "error_text", "error", "message", "reason"]);
    return {
      title: "已阻断",
      description: reason ? `阻断原因：${reason}` : "该 finding 已被证据约束阻断，因此没有可展示的 evidence link。",
    };
  }
  if (isInsufficient) {
    const reason = pickReason(payload, ["insufficient_cause", "missing_facts", "missing_facts_raw", "degraded_from", "reason", "message"]);
    return {
      title: "信息不足",
      description: reason ? `信息不足原因：${reason}` : "信息不足 finding 允许没有 evidence link；请结合结构化事实和原始病历确认缺口。",
    };
  }
  return {
    title: "缺少证据",
    description: "该非信息不足 finding 当前没有 evidence link，应检查证据绑定或 guardrail 是否按预期执行。",
  };
}

function SummaryTile({ label, value, status }: { label: string; value: string; status?: string | null }) {
  return (
    <div className="rounded-lg border border-faint bg-secondary px-4 py-3">
      <div className="flex items-center justify-between gap-2">
        <span className="text-xs text-muted-foreground">{label}</span>
        {status ? <Badge variant={statusBadge(status)}>{statusLabel(status)}</Badge> : null}
      </div>
      <div className="mt-2 break-all text-lg font-semibold text-foreground">{value}</div>
    </div>
  );
}

function EmptyState({ title, description }: { title: string; description?: string }) {
  return (
    <div className="rounded-lg border border-dashed border-faint bg-secondary px-6 py-10 text-center">
      <div className="font-medium text-foreground">{title}</div>
      {description ? <p className="mt-2 text-sm text-muted-foreground">{description}</p> : null}
    </div>
  );
}

function ErrorState({ message }: { message: string }) {
  const isDenied = message.includes("403") || message.includes("raw_phi_access_denied");
  return (
    <Alert variant={isDenied ? "default" : "destructive"}>
      {isDenied ? <Lock className="h-4 w-4" /> : <AlertTriangle className="h-4 w-4" />}
      <AlertTitle>{isDenied ? "无 raw 全文权限" : "加载失败"}</AlertTitle>
      <AlertDescription>{isDenied ? "当前账号可看摘要，但不能打开整页 OCR、raw section 或完整事实 JSON。" : message}</AlertDescription>
    </Alert>
  );
}

function PaginationBar({
  page,
  pageSize,
  total,
  onPageChange,
}: {
  page: number;
  pageSize: number;
  total: number;
  onPageChange: (page: number) => void;
}) {
  const maxPage = Math.max(1, Math.ceil(total / pageSize));
  return (
    <div className="flex items-center justify-between gap-3 text-sm text-muted-foreground">
      <span>
        第 {page} / {maxPage} 页，共 {total} 条
      </span>
      <div className="flex gap-2">
        <Button variant="outline" size="sm" disabled={page <= 1} onClick={() => onPageChange(page - 1)}>
          上一页
        </Button>
        <Button variant="outline" size="sm" disabled={page >= maxPage} onClick={() => onPageChange(page + 1)}>
          下一页
        </Button>
      </div>
    </div>
  );
}

export function CaseProcessingInspector({ runId, onRefresh }: CaseProcessingInspectorProps) {
  const router = useRouter();
  const pathname = usePathname();
  const searchParams = useSearchParams();
  const [summary, setSummary] = useState<CaseProcessingSummary | null>(null);
  const [loading, setLoading] = useState(true);
  const [refreshing, setRefreshing] = useState(false);
  const [error, setError] = useState<string | null>(null);

  const currentTab = activeProcessingTab(searchParams.get("processingTab"));

  const updateQuery = useCallback((updates: Record<string, string | number | null | undefined>) => {
    const params = new URLSearchParams(searchParams.toString());
    params.set("tab", "case-processing");
    for (const [key, value] of Object.entries(updates)) {
      if (value === null || value === undefined || value === "") {
        params.delete(key);
      } else {
        params.set(key, String(value));
      }
    }
    const query = params.toString();
    router.replace(`${pathname}${query ? `?${query}` : ""}`, { scroll: false });
  }, [pathname, router, searchParams]);

  const loadSummary = useCallback(async (silent = false) => {
    if (silent) {
      setRefreshing(true);
    } else {
      setLoading(true);
    }
    setError(null);
    try {
      const data = await getCaseProcessingSummary(runId);
      setSummary(data);
    } catch (err) {
      setError(err instanceof Error ? err.message : "加载病历拆解摘要失败");
    } finally {
      if (silent) {
        setRefreshing(false);
      } else {
        setLoading(false);
      }
    }
  }, [runId]);

  useEffect(() => {
    void loadSummary(false);
  }, [loadSummary]);

  if (loading) {
    return (
      <Card>
        <CardContent className="space-y-4 p-6">
          <Skeleton className="h-8 w-48" />
          <Skeleton className="h-24 w-full" />
          <Skeleton className="h-[420px] w-full" />
        </CardContent>
      </Card>
    );
  }

  if (error || !summary) {
    return <ErrorState message={error || "病历拆解摘要不可用"} />;
  }

  const nonTerminal = !summary.refresh?.is_terminal;
  const cancelled = summary.run.status === "cancelled" || Boolean(summary.run.cancel_requested_at);

  return (
    <div className="space-y-5">
      <Card className="gap-0">
        <CardHeader className="border-b border-faint">
          <div className="flex flex-col gap-4 lg:flex-row lg:items-start lg:justify-between">
            <div className="space-y-2">
              <CardTitle className="flex items-center gap-2 text-base">
                <FileText className="h-4 w-4" />
                病历拆解结果
              </CardTitle>
              <CardDescription>
                当前视图按 run 展示这次运行使用到的病例附件、页级文本、文书分段、结构化事实和证据链。
              </CardDescription>
            </div>
            <Button
              variant="outline"
              onClick={() => {
                onRefresh?.();
                void loadSummary(true);
              }}
              disabled={refreshing}
            >
              <RefreshCcw className="h-4 w-4" />
              {refreshing ? "刷新中" : "刷新"}
            </Button>
          </div>
        </CardHeader>
        <CardContent className="space-y-4 px-6 py-5">
          {nonTerminal ? (
            <Alert>
              <RefreshCcw className="h-4 w-4" />
              <AlertTitle>数据仍在生成</AlertTitle>
              <AlertDescription>Phase 1 使用手动刷新；各 tab 会显示已产生的部分数据。</AlertDescription>
            </Alert>
          ) : null}
          {cancelled ? (
            <Alert>
              <AlertTriangle className="h-4 w-4" />
              <AlertTitle>运行已取消</AlertTitle>
              <AlertDescription>以下展示的是取消前已经落库的部分处理结果。</AlertDescription>
            </Alert>
          ) : null}
          {!summary.run.can_view_raw_phi ? (
            <Alert>
              <Lock className="h-4 w-4" />
              <AlertTitle>raw 全文受限</AlertTitle>
              <AlertDescription>当前账号可以查看摘要和证据关系；整页 OCR、raw/OCR 对比、完整 section 文本和完整事实 JSON 需要 owner/admin 权限。</AlertDescription>
            </Alert>
          ) : null}
          <div className="grid gap-3 md:grid-cols-2 xl:grid-cols-4">
            <SummaryTile label="病例附件" value={String(summary.files.length)} status={summary.tabs.files?.status} />
            <SummaryTile label="页级文本" value={String(summary.tabs.pages?.count ?? 0)} status={summary.tabs.pages?.status} />
            <SummaryTile label="文书分段" value={String(summary.tabs.document_sections?.count ?? 0)} status={summary.tabs.document_sections?.status} />
            <SummaryTile label="Findings / Evidence" value={`${summary.tabs.evidence?.findings ?? 0} / ${summary.tabs.evidence?.evidence_links ?? 0}`} status={summary.tabs.evidence?.status} />
          </div>
        </CardContent>
      </Card>

      <Tabs
        value={currentTab}
        onValueChange={(value) => updateQuery({ processingTab: value, page: 1 })}
        className="space-y-4"
      >
        <TabsList className="w-full justify-start overflow-x-auto">
          <TabsTrigger value="pages">
            <FileText className="h-4 w-4" />
            页面解析
          </TabsTrigger>
          <TabsTrigger value="sections">
            <Layers className="h-4 w-4" />
            文书分段
          </TabsTrigger>
          <TabsTrigger value="facts">
            <Database className="h-4 w-4" />
            结构化事实
          </TabsTrigger>
          <TabsTrigger value="evidence">
            <ShieldCheck className="h-4 w-4" />
            证据与质控输出
          </TabsTrigger>
        </TabsList>

        <TabsContent value="pages">
          <ParsedPagesTab runId={runId} summary={summary} updateQuery={updateQuery} refreshKey={refreshing ? "refreshing" : "idle"} />
        </TabsContent>
        <TabsContent value="sections">
          <DocumentSectionsTab runId={runId} summary={summary} updateQuery={updateQuery} refreshKey={refreshing ? "refreshing" : "idle"} />
        </TabsContent>
        <TabsContent value="facts">
          <StructuredFactsTab runId={runId} summary={summary} />
        </TabsContent>
        <TabsContent value="evidence">
          <EvidenceTraceTab runId={runId} updateQuery={updateQuery} refreshKey={refreshing ? "refreshing" : "idle"} />
        </TabsContent>
      </Tabs>
    </div>
  );
}

function ParsedPagesTab({
  runId,
  summary,
  updateQuery,
  refreshKey,
}: {
  runId: string;
  summary: CaseProcessingSummary;
  updateQuery: (updates: Record<string, string | number | null | undefined>) => void;
  refreshKey: string;
}) {
  const searchParams = useSearchParams();
  const page = asPage(searchParams.get("page"));
  const q = searchParams.get("q") || "";
  const compare = searchParams.get("compare") === "1";
  const [draftQ, setDraftQ] = useState(q);
  const [data, setData] = useState<CaseProcessingPagesResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => setDraftQ(q), [q]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    getCaseProcessingPages(runId, { page, q, compare_raw_ocr: compare })
      .then((result) => {
        if (!cancelled) setData(result);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载页级文本失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [compare, page, q, refreshKey, runId]);

  return (
    <Card className="gap-0">
      <CardHeader className="border-b border-faint">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
          <div>
            <CardTitle className="text-base">页面解析</CardTitle>
            <CardDescription>默认展示 text_source 对应主文本；高级模式可同屏比较 raw_text 与 ocr_text。</CardDescription>
          </div>
          <div className="flex flex-wrap gap-2">
            <form
              className="flex gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                updateQuery({ processingTab: "pages", q: draftQ, page: 1 });
              }}
            >
              <Input className="h-9 w-52" value={draftQ} onChange={(event) => setDraftQ(event.target.value)} placeholder="搜索页文本" />
              <Button variant="outline" size="sm" type="submit">
                <Search className="h-4 w-4" />
              </Button>
            </form>
            <Button variant={compare ? "default" : "outline"} size="sm" onClick={() => updateQuery({ processingTab: "pages", compare: compare ? null : 1, page: 1 })}>
              <Eye className="h-4 w-4" />
              raw/OCR
            </Button>
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-4 px-6 py-5">
        <div className="grid gap-3 md:grid-cols-3">
          <SummaryTile label="状态" value={statusLabel(summary.tabs.pages?.status)} status={summary.tabs.pages?.status} />
          <SummaryTile label="页数" value={String(summary.tabs.pages?.count ?? 0)} />
          <SummaryTile label="raw 权限" value={summary.run.can_view_raw_phi ? "允许" : "受限"} />
        </div>
        {loading ? <Skeleton className="h-64 w-full" /> : error ? <ErrorState message={error} /> : !data || data.items.length === 0 ? (
          <EmptyState title={statusLabel(data?.status || summary.tabs.pages?.status)} description="当前 run 未产生页级缓存，或搜索条件没有命中。" />
        ) : (
          <>
            <div className="space-y-3">
              {data.items.map((item) => (
                <div key={item.pdf_page_id || `${item.source_file_id}-${item.page_number}`} className="rounded-lg border border-faint">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-faint px-4 py-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant="outline">第 {item.page_number ?? "-"} 页</Badge>
                      <span className="text-sm font-medium">{item.display_name || item.source_file_id || "-"}</span>
                      <Badge variant="secondary">{item.text_source || "unknown"}</Badge>
                    </div>
                    <span className="text-xs text-muted-foreground">raw {item.raw_text_len ?? 0} · OCR {item.ocr_text_len ?? 0}</span>
                  </div>
                  {compare ? (
                    <div className="grid gap-0 md:grid-cols-2">
                      <pre className="max-h-80 overflow-auto whitespace-pre-wrap border-b border-faint bg-secondary p-4 text-xs leading-6 md:border-b-0 md:border-r">raw_text{"\n\n"}{item.raw_text || ""}</pre>
                      <pre className="max-h-80 overflow-auto whitespace-pre-wrap bg-secondary p-4 text-xs leading-6">ocr_text{"\n\n"}{item.ocr_text || ""}</pre>
                    </div>
                  ) : (
                    <pre className="max-h-96 overflow-auto whitespace-pre-wrap bg-secondary p-4 text-xs leading-6">{item.main_text || ""}</pre>
                  )}
                </div>
              ))}
            </div>
            <PaginationBar page={data.page} pageSize={data.page_size} total={data.total} onPageChange={(next) => updateQuery({ processingTab: "pages", page: next })} />
          </>
        )}
      </CardContent>
    </Card>
  );
}

function DocumentSectionsTab({
  runId,
  summary,
  updateQuery,
  refreshKey,
}: {
  runId: string;
  summary: CaseProcessingSummary;
  updateQuery: (updates: Record<string, string | number | null | undefined>) => void;
  refreshKey: string;
}) {
  const searchParams = useSearchParams();
  const page = asPage(searchParams.get("page"));
  const q = searchParams.get("q") || "";
  const sectionType = searchParams.get("sectionType") || "";
  const includeText = searchParams.get("includeText") === "1";
  const [draftQ, setDraftQ] = useState(q);
  const [draftType, setDraftType] = useState(sectionType);
  const [data, setData] = useState<CaseProcessingDocumentSectionsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    setDraftQ(q);
    setDraftType(sectionType);
  }, [q, sectionType]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    getCaseProcessingDocumentSections(runId, { page, q, section_type: sectionType, include_text: includeText })
      .then((result) => {
        if (!cancelled) setData(result);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载文书分段失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [includeText, page, q, refreshKey, runId, sectionType]);

  return (
    <Card className="gap-0">
      <CardHeader className="border-b border-faint">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
          <div>
            <CardTitle className="text-base">文书分段</CardTitle>
            <CardDescription>只展示当前 run + 当前 section schema 命中的缓存；不静默 fallback 到其他 run。</CardDescription>
          </div>
          <div className="flex flex-wrap gap-2">
            <form
              className="flex flex-wrap gap-2"
              onSubmit={(event) => {
                event.preventDefault();
                updateQuery({ processingTab: "sections", q: draftQ, sectionType: draftType, page: 1 });
              }}
            >
              <Input className="h-9 w-44" value={draftType} onChange={(event) => setDraftType(event.target.value)} placeholder="section_type" />
              <Input className="h-9 w-52" value={draftQ} onChange={(event) => setDraftQ(event.target.value)} placeholder="搜索文书" />
              <Button variant="outline" size="sm" type="submit">
                <Search className="h-4 w-4" />
              </Button>
            </form>
            <Button variant={includeText ? "default" : "outline"} size="sm" onClick={() => updateQuery({ processingTab: "sections", includeText: includeText ? null : 1, page: 1 })}>
              <Eye className="h-4 w-4" />
              全文
            </Button>
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-4 px-6 py-5">
        <div className="grid gap-3 md:grid-cols-3">
          <SummaryTile label="状态" value={statusLabel(summary.tabs.document_sections?.status)} status={summary.tabs.document_sections?.status} />
          <SummaryTile label="sections" value={String(summary.tabs.document_sections?.count ?? 0)} />
          <SummaryTile label="schema hash" value={summary.tabs.document_sections?.section_schema_hash || "-"} />
        </div>
        {data?.diagnostic_rows && data.diagnostic_rows.length > 0 && data.status !== "ready" ? (
          <Alert>
            <AlertTriangle className="h-4 w-4" />
            <AlertTitle>未命中当前 run/schema</AlertTitle>
            <AlertDescription>同 case 存在其他分段缓存，详情见下方诊断行。</AlertDescription>
          </Alert>
        ) : null}
        {loading ? <Skeleton className="h-64 w-full" /> : error ? <ErrorState message={error} /> : !data || data.items.length === 0 ? (
          <div className="space-y-4">
            <EmptyState title={statusLabel(data?.status || summary.tabs.document_sections?.status)} description={data?.message || "当前 run/schema 未生成可展示的文书分段。"} />
            {data?.diagnostic_rows?.length ? (
              <Table>
                <TableHeader>
                  <TableRow>
                    <TableHead>schema</TableHead>
                    <TableHead>source_run_id</TableHead>
                    <TableHead>状态</TableHead>
                    <TableHead>更新时间</TableHead>
                  </TableRow>
                </TableHeader>
                <TableBody>
                  {data.diagnostic_rows.map((row, index) => (
                    <TableRow key={index}>
                      <TableCell className="font-mono text-xs">{String(row.section_schema_hash || "-")}</TableCell>
                      <TableCell className="font-mono text-xs">{String(row.source_run_id || "-")}</TableCell>
                      <TableCell>{String(row.section_status || "-")}</TableCell>
                      <TableCell>{String(row.updated_at || "-")}</TableCell>
                    </TableRow>
                  ))}
                </TableBody>
              </Table>
            ) : null}
          </div>
        ) : (
          <>
            <div className="space-y-3">
              {data.items.map((item) => (
                <div key={item.index} className="rounded-lg border border-faint">
                  <div className="flex flex-wrap items-center justify-between gap-2 border-b border-faint px-4 py-3">
                    <div className="flex flex-wrap items-center gap-2">
                      <Badge variant="outline">{item.section_type || "unknown"}</Badge>
                      <span className="text-sm font-medium">{item.instance_name || `section ${item.index + 1}`}</span>
                    </div>
                    <span className="text-xs text-muted-foreground">页 {item.pages?.join(", ") || "-"} · {item.char_count ?? 0} 字</span>
                  </div>
                  <pre className="max-h-96 overflow-auto whitespace-pre-wrap bg-secondary p-4 text-xs leading-6">{includeText ? item.text || "" : item.text_preview || ""}</pre>
                </div>
              ))}
            </div>
            <PaginationBar page={data.page} pageSize={data.page_size} total={data.total} onPageChange={(next) => updateQuery({ processingTab: "sections", page: next })} />
          </>
        )}
      </CardContent>
    </Card>
  );
}

function StructuredFactsTab({ runId, summary }: { runId: string; summary: CaseProcessingSummary }) {
  const [mode, setMode] = useState<"summary" | "full">("summary");
  const [data, setData] = useState<CaseProcessingStructuredFactsResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    getCaseProcessingStructuredFacts(runId, mode)
      .then((result) => {
        if (!cancelled) setData(result);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载结构化事实失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [mode, runId]);

  return (
    <Card className="gap-0">
      <CardHeader className="border-b border-faint">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
          <div>
            <CardTitle className="text-base">该病例当前结构化事实</CardTitle>
            <CardDescription>case_structured_facts 是 case-scoped 单行缓存；这里会明确显示 source_run_id。</CardDescription>
          </div>
          <Button variant={mode === "full" ? "default" : "outline"} size="sm" onClick={() => setMode((value) => value === "full" ? "summary" : "full")}>
            <Eye className="h-4 w-4" />
            {mode === "full" ? "摘要模式" : "完整 JSON"}
          </Button>
        </div>
      </CardHeader>
      <CardContent className="space-y-4 px-6 py-5">
        <div className="grid gap-3 md:grid-cols-3">
          <SummaryTile label="状态" value={statusLabel(summary.tabs.structured_facts?.status)} status={summary.tabs.structured_facts?.status} />
          <SummaryTile label="source_run_id" value={summary.tabs.structured_facts?.source_run_id || "-"} />
          <SummaryTile label="当前 run 来源" value={summary.tabs.structured_facts?.is_current_run_source ? "是" : "否"} />
        </div>
        {data?.warning ? (
          <Alert>
            <AlertTriangle className="h-4 w-4" />
            <AlertTitle>不是本次 run 快照</AlertTitle>
            <AlertDescription>{data.warning}</AlertDescription>
          </Alert>
        ) : null}
        {loading ? <Skeleton className="h-64 w-full" /> : error ? <ErrorState message={error} /> : !data ? (
          <EmptyState title="暂无结构化事实" />
        ) : (
          <div className="space-y-4">
            {data.grounded_fact_summary ? (
              <Card className="gap-0 border-primary/25">
                <CardHeader className="border-b border-faint py-3">
                  <div className="flex flex-wrap items-center justify-between gap-2">
                    <div>
                      <CardTitle className="text-sm">证据化患者事实</CardTitle>
                      <CardDescription>只把已通过原文校验的事实交给后续临床推理；完整事实与原文仅在完整模式中展示。</CardDescription>
                    </div>
                    <Badge variant={data.grounded_fact_summary.coverage?.complete ? "success" : "warning"}>
                      已处理 {data.grounded_fact_summary.coverage?.processed_units ?? 0}/{data.grounded_fact_summary.coverage?.eligible_units ?? 0} 个来源单元
                    </Badge>
                  </div>
                </CardHeader>
                {mode === "full" && data.grounded_fact_set ? (
                  <CardContent className="p-0">
                    <div className="grid grid-cols-[7rem_minmax(0,1fr)_6rem_8rem] bg-secondary px-4 py-2 text-xs font-medium text-muted-foreground">
                      <span>类型</span><span>结构化事实</span><span>状态</span><span>原文</span>
                    </div>
                    {(data.grounded_fact_set.facts || []).map((fact, index) => {
                      const source = fact.source_refs?.[0];
                      const page = source?.locator?.page_no;
                      return (
                        <div key={fact.fact_id || index} className="grid grid-cols-[7rem_minmax(0,1fr)_6rem_8rem] items-start border-t border-faint px-4 py-2 text-sm">
                          <span className="text-muted-foreground">{fact.fact_type || "事实"}</span>
                          <span className="break-words pr-3">{String(fact.value?.text || JSON.stringify(fact.value || {}))}</span>
                          <span className={fact.status === "verified" ? "text-success-fg" : "text-warning-fg"}>{fact.status === "verified" ? "已验证" : "待复核"}</span>
                          <span className="text-primary">{source?.locator?.page_semantics === "manual_note" ? "人工备注" : page ? `第 ${page} 页` : "定位待核"}</span>
                        </div>
                      );
                    })}
                    {!data.grounded_fact_set.facts?.length ? <div className="px-4 py-6 text-center text-sm text-muted-foreground">本次没有形成可审核事实。</div> : null}
                  </CardContent>
                ) : (
                  <CardContent className="px-4 py-3 text-sm text-muted-foreground">
                    已形成 {data.grounded_fact_summary.fact_count ?? 0} 条候选事实；切换到完整模式可查看获准的原文定位。
                  </CardContent>
                )}
              </Card>
            ) : null}
            {data.pharmacy_core_summary ? (
              <Card className="gap-0">
                <CardHeader className="border-b border-faint py-3">
                  <CardTitle className="text-sm">药学 L1 v0 摘要</CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <pre className="max-h-80 overflow-auto whitespace-pre-wrap bg-secondary p-4 text-xs leading-6">{formatJson(data.pharmacy_core_summary)}</pre>
                </CardContent>
              </Card>
            ) : null}
            <div className="grid gap-4 lg:grid-cols-2">
              <Card className="gap-0">
                <CardHeader className="border-b border-faint py-3">
                  <CardTitle className="text-sm">患者事实</CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <pre className="max-h-[520px] overflow-auto whitespace-pre-wrap bg-secondary p-4 text-xs leading-6">{formatJson(mode === "full" ? data.patient_facts : data.patient_facts_summary)}</pre>
                </CardContent>
              </Card>
              <Card className="gap-0">
                <CardHeader className="border-b border-faint py-3">
                  <CardTitle className="text-sm">临床事实</CardTitle>
                </CardHeader>
                <CardContent className="p-0">
                  <pre className="max-h-[520px] overflow-auto whitespace-pre-wrap bg-secondary p-4 text-xs leading-6">{formatJson(mode === "full" ? data.clinical_facts : data.clinical_facts_summary)}</pre>
                </CardContent>
              </Card>
            </div>
          </div>
        )}
      </CardContent>
    </Card>
  );
}

function EvidenceTraceTab({
  runId,
  updateQuery,
  refreshKey,
}: {
  runId: string;
  updateQuery: (updates: Record<string, string | number | null | undefined>) => void;
  refreshKey: string;
}) {
  const searchParams = useSearchParams();
  const page = asPage(searchParams.get("page"));
  const sourceScope = (searchParams.get("sourceScope") || "") as "" | "case" | "kb";
  const findingId = searchParams.get("finding") || "";
  const evidenceAnchor = searchParams.get("evidence") || "";
  const [data, setData] = useState<CaseProcessingEvidenceResponse | null>(null);
  const [loading, setLoading] = useState(false);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    getCaseProcessingEvidence(runId, { page, source_scope: sourceScope, finding_id: findingId })
      .then((result) => {
        if (!cancelled) setData(result);
      })
      .catch((err) => {
        if (!cancelled) setError(err instanceof Error ? err.message : "加载证据失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [findingId, page, refreshKey, runId, sourceScope]);

  useEffect(() => {
    if (!evidenceAnchor || loading || typeof document === "undefined") return;
    const timer = window.setTimeout(() => {
      document.getElementById(`evidence-${evidenceAnchor}`)?.scrollIntoView({ block: "center", behavior: "smooth" });
    }, 80);
    return () => window.clearTimeout(timer);
  }, [data, evidenceAnchor, loading]);

  const scopeButtons = useMemo(() => [
    { label: "全部", value: "" },
    { label: "病例", value: "case" },
    { label: "KB", value: "kb" },
  ], []);

  return (
    <Card className="gap-0">
      <CardHeader className="border-b border-faint">
        <div className="flex flex-col gap-3 lg:flex-row lg:items-start lg:justify-between">
          <div>
            <CardTitle className="text-base">证据与质控输出</CardTitle>
            <CardDescription>展示 finding/evidence 关系；原文和 KB 预览复用已有 document source / kb chunk endpoint。</CardDescription>
          </div>
          <div className="flex flex-wrap gap-2">
            {scopeButtons.map((item) => (
              <Button
                key={item.value || "all"}
                variant={sourceScope === item.value ? "default" : "outline"}
                size="sm"
                onClick={() => updateQuery({ processingTab: "evidence", sourceScope: item.value || null, finding: null, evidence: null, page: 1 })}
              >
                {item.label}
              </Button>
            ))}
          </div>
        </div>
      </CardHeader>
      <CardContent className="space-y-4 px-6 py-5">
        {loading ? <Skeleton className="h-64 w-full" /> : error ? <ErrorState message={error} /> : !data || data.items.length === 0 ? (
          <EmptyState title={statusLabel(data?.status)} description="未找到符合条件的 finding/evidence。" />
        ) : (
          <>
            <div className="space-y-3">
              {data.items.map((finding) => (
                <div key={finding.finding_id} className="rounded-lg border border-faint">
                  <div className="flex flex-wrap items-start justify-between gap-3 border-b border-faint px-4 py-3">
                    <div className="space-y-1">
                      <div className="flex flex-wrap items-center gap-2">
                        <Badge variant={finding.blocked ? "destructive" : "outline"}>{finding.finding_type || "finding"}</Badge>
                        <span className="font-mono text-xs text-muted-foreground">{finding.finding_id}</span>
                      </div>
                      <div className="text-sm font-medium">{finding.title || finding.recommendation || "未命名 finding"}</div>
                    </div>
                    <Button variant="outline" size="sm" onClick={() => updateQuery({ processingTab: "evidence", finding: finding.finding_id, evidence: null, page: 1 })}>
                      <LinkIcon className="h-4 w-4" />
                      定位
                    </Button>
                  </div>
                  <div className="space-y-3 px-4 py-4">
                    {finding.evidence.length === 0 ? (
                      <Alert>
                        <AlertTriangle className="h-4 w-4" />
                        <AlertTitle>{noEvidenceCopy(finding).title}</AlertTitle>
                        <AlertDescription>{noEvidenceCopy(finding).description}</AlertDescription>
                      </Alert>
                    ) : finding.evidence.map((ev) => (
                      <div
                        key={ev.evidence_id}
                        id={`evidence-${ev.evidence_id}`}
                        className={cn(
                          "rounded-lg border border-faint bg-secondary p-3",
                          ev.evidence_id === evidenceAnchor && "border-primary bg-background ring-2 ring-primary",
                        )}
                      >
                        <div className="flex flex-wrap items-start justify-between gap-2">
                          <div className="flex flex-wrap items-center gap-2">
                            <Badge variant="secondary">{ev.source_kind || ev.source_scope || "source"}</Badge>
                            <span className="text-sm font-medium">{ev.doc_title || ev.source_id || "-"}</span>
                            {ev.page_no ? <span className="text-xs text-muted-foreground">第 {ev.page_no} 页</span> : null}
                          </div>
                          <Button
                            variant="ghost"
                            size="sm"
                            onClick={() => updateQuery({ processingTab: "evidence", finding: finding.finding_id, evidence: ev.evidence_id, page: data.page })}
                          >
                            <LinkIcon className="h-4 w-4" />
                            证据
                          </Button>
                        </div>
                        {ev.quote_text ? <p className="mt-2 text-sm leading-6 text-muted-foreground">{ev.quote_text}</p> : null}
                        <div className="mt-3 flex flex-wrap gap-2">
                          {ev.document_source_meta_url ? <Badge variant="outline">document-source</Badge> : null}
                          {ev.kb_chunk_preview_url ? <Badge variant="outline">kb-preview</Badge> : null}
                          {ev.source_chunk_id ? <span className="font-mono text-xs text-muted-foreground">{ev.source_chunk_id}</span> : null}
                        </div>
                      </div>
                    ))}
                  </div>
                </div>
              ))}
            </div>
            <PaginationBar page={data.page} pageSize={data.page_size} total={data.total} onPageChange={(next) => updateQuery({ processingTab: "evidence", evidence: null, page: next })} />
          </>
        )}
      </CardContent>
    </Card>
  );
}

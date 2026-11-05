"use client";

import { useEffect, useMemo, useState } from "react";
import { ReparseGuardDialog } from "@/components/library/text-supplement/ReparseGuardDialog";
import { reparseSupplementPreflight, type ReparsePreflight } from "@/lib/api";
import Link from "next/link";
import {
  Eye,
  FileClock,
  FileSearch,
  Info,
  Loader2,
  RefreshCcw,
  ShieldAlert,
  UploadCloud,
} from "lucide-react";
import {
  Select,
  SelectContent,
  SelectItem,
  SelectTrigger,
  SelectValue,
} from "@/components/ui/select";
import {
  Table,
  TableBody,
  TableCell,
  TableHead,
  TableHeader,
  TableRow,
} from "@/components/ui/table";
import {
  Tooltip,
  TooltipContent,
  TooltipProvider,
  TooltipTrigger,
} from "@/components/ui/tooltip";
import { toast } from "sonner";
import {
  KbDocument,
  PdfParseEngineInfo,
  DepartmentItem,
  getPdfParseEngine,
  listKbDocuments,
  listDepartments,
  reindexKbDocument,
  reparseKbDocument,
  uploadKbLibraryDocuments,
} from "@/lib/api";
import {
  ingestStageBadge,
  PARTIAL_QA_EXPLANATION,
  PARTIAL_QA_LABEL,
  canReprocessDocument,
  countByAvailability,
  warningMessages,
} from "@/lib/document-availability";
import { Header } from "@/components/layout/header";
import { KbPreviewDrawer } from "@/components/kb/KbPreviewDrawer";
import { Main } from "@/components/layout/main";
import { EmptyState } from "@/components/shared/EmptyState";
import { PageSectionCard } from "@/components/shared/PageSectionCard";
import { SectionSkeleton } from "@/components/shared/SectionSkeleton";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import { Input } from "@/components/ui/input";

const STRATEGY_LABELS: Record<string, string> = {
  fast: "Fast",
  vlm_ocr: "选择性 OCR",
  force_vlm_ocr: "强制全页 OCR",
  mineru_table_first: "MinerU 精确解析（表格优先）",
};

function MetricCard({
  label,
  value,
  hint,
  tone = "default",
}: {
  label: string;
  value: string;
  hint: string;
  tone?: "default" | "success" | "danger";
}) {
  return (
    <div
      title={hint}
      className={[
        "flex min-h-[38px] items-center justify-between gap-2 rounded-md border px-2 py-1 shadow-sm",
        tone === "success"
          ? "border-success-border bg-success-bg"
          : tone === "danger"
            ? "border-danger-border bg-danger-bg"
            : "border-faint bg-card",
      ].join(" ")}
    >
      <div className="min-w-0 text-[9px] font-medium tracking-wide text-muted-foreground">{label}</div>
      <div className="shrink-0 text-sm font-semibold tracking-tight text-foreground">{value}</div>
    </div>
  );
}

export default function KbPage(): JSX.Element {
  // Upload form state
  const [uploadDocType, setUploadDocType] = useState<"guideline" | "paper" | "consensus" | "policy">("guideline");
  const [uploadVersionLabel, setUploadVersionLabel] = useState("");
  const [uploadEffectiveDate, setUploadEffectiveDate] = useState("");
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);
  const [uploadKbTier, setUploadKbTier] = useState<"system" | "department" | "personal">("system");
  const [uploadDeptId, setUploadDeptId] = useState("");
  const [deptList, setDeptList] = useState<DepartmentItem[]>([]);

  const [documents, setDocuments] = useState<KbDocument[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [docActionLoading, setDocActionLoading] = useState<Record<string, string>>({});

  // PDF parse engine settings
  const [engineInfo, setEngineInfo] = useState<PdfParseEngineInfo | null>(null);

  // Preview drawer state
  const [previewDocId, setPreviewDocId] = useState<string | null>(null);
  const [previewOpen, setPreviewOpen] = useState(false);

  // Pagination state for doc table
  const [docPage, setDocPage] = useState(1);
  const [docPageSize, setDocPageSize] = useState(10);

  useEffect(() => {
    void loadAll();
    void listDepartments().then(setDeptList).catch(() => {});
  }, []);

  const hasProcessingDocuments = documents.some((doc) =>
    ingestStageBadge(doc).state === "processing" || ["queued", "running"].includes(doc.latest_ingest_request_status ?? ""),
  );
  useEffect(() => {
    if (!hasProcessingDocuments) return;
    let active = true;
    let inFlight = false;
    const timer = window.setInterval(async () => {
      if (inFlight) return;
      inFlight = true;
      try {
        const next = await listKbDocuments();
        if (active) setDocuments(next);
      } catch {
        // Retain the last known state; the next bounded polling tick retries.
      } finally {
        inFlight = false;
      }
    }, 2000);
    return () => { active = false; window.clearInterval(timer); };
  }, [hasProcessingDocuments]);

  function sleep(ms: number): Promise<void> {
    return new Promise((resolve) => {
      setTimeout(resolve, ms);
    });
  }

  async function loadDocumentsOnly(): Promise<void> {
    setLoadingDocs(true);
    const attempts = 3;
    let lastError: unknown = null;
    for (let i = 1; i <= attempts; i += 1) {
      try {
        const docs = await listKbDocuments();
        setDocuments(docs);
        setLoadingDocs(false);
        return;
      } catch (error) {
        lastError = error;
        if (i < attempts) await sleep(350 * i);
      }
    }
    toast.error(lastError instanceof Error ? `加载文档失败: ${lastError.message}` : "加载文档失败");
    setLoadingDocs(false);
  }

  async function loadEngineSettings(): Promise<void> {
    try {
      const info = await getPdfParseEngine();
      setEngineInfo(info);
    } catch {
      // Settings API may not be available yet — silently ignore
    }
  }

  async function loadAll(): Promise<void> {
    await Promise.all([loadDocumentsOnly(), loadEngineSettings()]);
  }

  async function handleUpload(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!selectedFiles.length) {
      toast.warning("请先选择文档文件");
      return;
    }
    setUploading(true);
    try {
      const result = await uploadKbLibraryDocuments({
        files: selectedFiles,
        doc_type: uploadDocType,
        version_label: uploadVersionLabel.trim() || undefined,
        effective_date: uploadEffectiveDate || undefined,
        kb_tier: uploadKbTier,
        department_id: uploadKbTier === "department" ? uploadDeptId : undefined,
      });
      if ((result as any).partial_success) {
        const failedCount = ((result as any).failed || []).length;
        toast.warning(`${result.doc_ids.length} 份文档已入队，${failedCount} 份入队失败（任务队列不可用）`);
      } else {
        toast.success(`上传成功，新增 ${result.doc_ids.length} 份文档`);
      }
      setSelectedFiles([]);
      setUploadDocType("guideline");
      setUploadVersionLabel("");
      setUploadEffectiveDate("");
      await loadDocumentsOnly();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "上传失败");
      // Refresh list even on error — failed docs may have been created
      await loadDocumentsOnly();
    } finally {
      setUploading(false);
    }
  }

  const [reparseGuard, setReparseGuard] = useState<{
    docId: string;
    preflight: ReparsePreflight;
  } | null>(null);

  async function onDocumentAction(
    docId: string,
    action: "reparse" | "reindex",
    proof?: ReparsePreflight,
  ): Promise<void> {
    if (action === "reparse" && !proof) {
      try {
        setReparseGuard({
          docId,
          preflight: await reparseSupplementPreflight(docId, "kb_reparse"),
        });
      } catch (e) {
        toast.error(e instanceof Error ? e.message : "无法检查正文版本。");
      }
      return;
    }
    setDocActionLoading((prev) => ({ ...prev, [docId]: action }));
    try {
      if (action === "reparse") {
        await reparseKbDocument(docId, proof);
        toast.success("已加入重解析队列");
      } else {
        await reindexKbDocument(docId);
        toast.success("已加入重建索引队列");
      }
      await loadDocumentsOnly();
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "操作失败");
    } finally {
      setDocActionLoading((prev) => {
        const next = { ...prev };
        delete next[docId];
        return next;
      });
    }
  }

  function isDocLocked(doc: KbDocument): boolean {
    // Deferred documents carry `parse_status='pending'` by contract but nothing
    // is queued for them. They are locked for a different reason: creating a
    // request is exactly what the paused mode exists to prevent, so 重解析 /
    // 重建索引 must stay disabled until ingest is resumed.
    if (!canReprocessDocument(doc)) return true;
    return (
      doc.parse_status === "pending" ||
      doc.parse_status === "running" ||
      doc.index_status === "queued" ||
      doc.index_status === "running"
    );
  }

  // Paginate documents client-side
  const paginatedDocs = useMemo(() => {
      <ReparseGuardDialog
        preflight={reparseGuard?.preflight || null}
        onCancel={() => setReparseGuard(null)}
        onConfirm={() => {
          const guard = reparseGuard!;
          setReparseGuard(null);
          void onDocumentAction(guard.docId, "reparse", guard.preflight);
        }}
      />;
    const start = (docPage - 1) * docPageSize;
    return documents.slice(start, start + docPageSize);
  }, [documents, docPage, docPageSize]);
  // Availability buckets, not raw status buckets. `deferred` gets its own count:
  // it holds `parse_status='pending'` by contract, so folding it into 处理中
  // would make a deliberately paused deployment look like a stuck queue.
  const availabilityCounts = useMemo(() => countByAvailability(documents), [documents]);
  const readyCount = availabilityCounts.ready;
  const warningCount = availabilityCounts.warning;
  const processingCount = availabilityCounts.processing;
  const deferredCount = availabilityCounts.deferred;
  const failedCount = availabilityCounts.failed;
  const boundCount = useMemo(
    () => documents.filter((doc) => (doc.bound_skill_count || doc.bound_skills?.length || 0) > 0).length,
    [documents],
  );
  const selectedFileNames = selectedFiles.slice(0, 3).map((file) => file.name);

  return (
    <>
      <Header breadcrumbs={[{ label: "管理", href: "/platform-config" }, { label: "知识库" }]} />
      <Main className="space-y-6">
        <section className="overflow-hidden rounded-2xl border border-faint shadow-sm">
          <div className="bg-card px-4 py-3">
            <div className="flex flex-col gap-2.5 xl:flex-row xl:items-center xl:justify-between">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <h1 className="text-[23px] font-semibold tracking-tight text-foreground">知识库文档中心</h1>
                <Badge variant="secondary" className="bg-background/80">
                  病例 / 沙箱默认 {engineInfo ? STRATEGY_LABELS[engineInfo.default_engine] || engineInfo.default_engine : "读取中"}
                </Badge>
                {selectedFiles.length > 0 ? (
                  <Badge variant="warning" className="bg-background/80">待上传 {selectedFiles.length} 份</Badge>
                ) : null}
              </div>

              <div className="grid gap-1.5 sm:grid-cols-2 xl:min-w-[608px] xl:grid-cols-3">
                <MetricCard
                  label="已可检索"
                  value={String(readyCount)}
                  hint="解析和索引都成功，适合直接绑定到 Skill。"
                  tone="success"
                />
                <MetricCard
                  label={PARTIAL_QA_LABEL}
                  value={String(warningCount)}
                  hint={PARTIAL_QA_EXPLANATION}
                />
                <MetricCard
                  label="处理中"
                  value={String(processingCount)}
                  hint="仍在解析或索引，建议先观察队列进度。"
                />
                <MetricCard
                  label="索引暂缓"
                  value={String(deferredCount)}
                  hint="已接收但未入队：索引处于暂缓模式，恢复后才会自动处理，其间不能重解析。"
                />
                <MetricCard
                  label="需要修复"
                  value={String(failedCount)}
                  hint="解析或索引失败，可在下方触发重解析或重建索引。"
                  tone="danger"
                />
                <MetricCard
                  label="已绑定 Skill"
                  value={String(boundCount)}
                  hint="至少已和一个能力建立引用关系。"
                />
              </div>
            </div>
          </div>
        </section>

        {engineInfo && !engineInfo.vlm_ocr_enabled ? (
          <Alert>
            <Info className="h-4 w-4" />
            <AlertTitle>OCR adapter 当前未启用</AlertTitle>
            <AlertDescription>
              你仍然可以继续使用当前可用的解析方式；OCR provider 和默认策略请在系统设置中统一维护。
            </AlertDescription>
          </Alert>
        ) : null}

        <div className="grid gap-6 xl:grid-cols-[minmax(0,1.2fr)_360px]">
          <PageSectionCard
            title="文档上传"
            description="上传文档后可以查看入队状态、索引进度和处理反馈。"
          >
            <div className="space-y-5 px-6 py-5">
              <form onSubmit={(e) => void handleUpload(e)} className="space-y-5">
                <div className="grid gap-4 md:grid-cols-2 mb-4">
                  <div className="space-y-1.5">
                    <label className="text-badge text-muted-foreground">知识库层级</label>
                    <Select value={uploadKbTier} onValueChange={(v) => { setUploadKbTier(v as "system" | "department" | "personal"); if (v !== "department") setUploadDeptId(""); }}>
                      <SelectTrigger className="h-10"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="system">全局（所有用户可读）</SelectItem>
                        <SelectItem value="department">部门级（仅同部门可读）</SelectItem>
                        <SelectItem value="personal">个人（仅上传者可读）</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  {uploadKbTier === "department" ? (
                    <div className="space-y-1.5">
                      <label className="text-badge text-muted-foreground">目标部门</label>
                      <Select value={uploadDeptId} onValueChange={setUploadDeptId}>
                        <SelectTrigger className="h-10"><SelectValue placeholder="选择部门" /></SelectTrigger>
                        <SelectContent>
                          {deptList.map((d) => (
                            <SelectItem key={d.department_id} value={d.department_id}>{d.name}</SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                    </div>
                  ) : null}
                </div>
                <div className="grid gap-4 md:grid-cols-3">
                  <div className="space-y-1.5">
                    <label className="text-badge text-muted-foreground">文档类型</label>
                    <Select value={uploadDocType} onValueChange={(value) => setUploadDocType(value as "guideline" | "paper" | "consensus" | "policy")}>
                      <SelectTrigger className="h-10">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="guideline">指南 guideline</SelectItem>
                        <SelectItem value="paper">文献 paper</SelectItem>
                        <SelectItem value="consensus">共识 consensus</SelectItem>
                        <SelectItem value="policy">医保政策 policy</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="space-y-1.5">
                    <label className="text-badge text-muted-foreground">版本号</label>
                    <Input
                      className="h-10"
                      placeholder="可选，如 2024 版"
                      value={uploadVersionLabel}
                      onChange={(e) => setUploadVersionLabel(e.target.value)}
                    />
                  </div>
                  <div className="space-y-1.5">
                    <label className="text-badge text-muted-foreground">生效日期</label>
                    <Input
                      className="h-10"
                      type="date"
                      value={uploadEffectiveDate}
                      onChange={(e) => setUploadEffectiveDate(e.target.value)}
                    />
                  </div>
                </div>

                <div className="rounded-2xl border border-dashed border-faint bg-secondary px-5 py-5">
                  <div className="flex flex-col gap-4 lg:flex-row lg:items-end lg:justify-between">
                    <div className="space-y-2">
                      <div className="flex items-center gap-2 text-caption font-medium text-foreground">
                        <UploadCloud className="h-4 w-4 text-muted-foreground" />
                        上传文件
                      </div>
                      <p className="text-caption-light leading-6 text-muted-foreground">
                        支持 `.pdf`、`.doc`、`.docx`、`.txt`、`.md`、`.rtf`。文件会按当前类型和版本信息进入原有的入库流程。
                      </p>
                      {selectedFiles.length > 0 ? (
                        <div className="flex flex-wrap gap-2">
                          {selectedFileNames.map((fileName) => (
                            <Badge key={fileName} variant="secondary">{fileName}</Badge>
                          ))}
                          {selectedFiles.length > selectedFileNames.length ? (
                            <Badge variant="secondary">另有 {selectedFiles.length - selectedFileNames.length} 份文件</Badge>
                          ) : null}
                        </div>
                      ) : null}
                    </div>
                    <div className="w-full max-w-sm space-y-3">
                      <input
                        type="file"
                        accept=".pdf,.doc,.docx,.txt,.md,.rtf"
                        multiple
                        className="block w-full text-sm text-foreground file:mr-3 file:rounded-lg file:border-0 file:bg-secondary file:px-3 file:py-2 file:text-sm file:font-medium"
                        onChange={(event) => {
                          const files = event.target.files ? Array.from(event.target.files) : [];
                          setSelectedFiles(files);
                        }}
                      />
                      <Button type="submit" className="w-full" disabled={uploading}>
                        {uploading ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <UploadCloud className="mr-2 h-4 w-4" />}
                        上传文档
                      </Button>
                    </div>
                  </div>
                </div>
              </form>
            </div>
          </PageSectionCard>

          <div className="space-y-6">
            {engineInfo ? (
              <PageSectionCard
                title="病例分析 / 沙箱 PDF 默认配置"
                description="以下默认策略仅用于病例分析与沙箱；不影响本页通过资料库上传的 PDF。"
              >
                <div className="space-y-4 px-6 py-5">
                  <div className="flex flex-wrap items-center gap-2">
                    <Badge variant="outline">
                      病例 / 沙箱默认 {STRATEGY_LABELS[engineInfo.default_engine] || engineInfo.default_engine}
                    </Badge>
                    <Badge variant={engineInfo.ocr_adapter_ready ? "success" : "secondary"}>
                      {engineInfo.ocr_provider_label || "未知 OCR provider"}
                    </Badge>
                    <Badge variant={engineInfo.vlm_ocr_enabled ? "success" : "secondary"}>
                      OCR {engineInfo.vlm_ocr_enabled ? "enabled" : "disabled"}
                    </Badge>
                  </div>
                  <div className="rounded-2xl border border-faint bg-secondary px-4 py-4 text-caption-light leading-6 text-muted-foreground">
                    本页上传通过统一资料库入库，PDF 固定使用 MinerU 精确解析（表格优先），不随病例 / 沙箱默认策略切换。已有文档不会因更改默认设置自动重解析；需要更新原文时，请到资料库查看文件的解析状态和可用恢复操作。
                  </div>
                  <Button variant="outline" size="sm" asChild>
                    <Link href="/admin-settings">
                      <FileSearch className="mr-2 h-4 w-4" />
                      打开系统设置
                    </Link>
                  </Button>
                </div>
              </PageSectionCard>
            ) : (
              <PageSectionCard title="病例分析 / 沙箱 PDF 默认配置" description="读取设置接口中。">
                <SectionSkeleton rows={3} variant="list" />
              </PageSectionCard>
            )}

            <PageSectionCard
              title="入库提醒"
              description="上传前后关注这些要点，可以让知识文档更快进入可用状态。"
            >
              <div className="space-y-4 px-6 py-5">
                <div className="rounded-2xl border border-faint bg-secondary px-4 py-4">
                  <div className="flex items-center gap-2 text-caption font-medium text-foreground">
                    <FileSearch className="h-4 w-4 text-muted-foreground" />
                    建议先观察解析状态
                  </div>
                  <p className="mt-2 text-caption-light leading-6 text-muted-foreground">
                    解析和索引都成功后，文档才更适合用于检索和绑定。失败文档可以在下方直接加入重解析或重建索引队列。
                  </p>
                </div>
                <div className="rounded-2xl border border-faint bg-secondary px-4 py-4">
                  <div className="flex items-center gap-2 text-caption font-medium text-foreground">
                    <ShieldAlert className="h-4 w-4 text-muted-foreground" />
                    绑定 Skill 前先确认版本
                  </div>
                  <p className="mt-2 text-caption-light leading-6 text-muted-foreground">
                    如果同名指南有多个版本，建议补全版本号和生效日期，方便后续溯源与绑定管理。
                  </p>
                </div>
              </div>
            </PageSectionCard>
          </div>
        </div>

        <PageSectionCard
          title={`知识库文档列表（${documents.length}）`}
          description="沿用当前文档明细与操作接口，重点提升状态扫描效率和异常可见性。"
          action={(
            <Button variant="outline" size="sm" onClick={() => void loadDocumentsOnly()} disabled={loadingDocs}>
              {loadingDocs ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <RefreshCcw className="mr-2 h-4 w-4" />}
              刷新文档
            </Button>
          )}
        >
          {loadingDocs ? (
            <SectionSkeleton rows={6} variant="table" />
          ) : documents.length === 0 ? (
            <div className="px-6 py-6">
              <EmptyState
                icon={<FileClock className="h-10 w-10" />}
                title="知识库里还没有文档"
                description="上传第一批指南或文献后，这里会显示解析状态、索引结果和已绑定 Skill。"
                action={(
                  <Button variant="outline" onClick={() => void loadDocumentsOnly()}>
                    <RefreshCcw className="mr-2 h-4 w-4" />
                    重新检查
                  </Button>
                )}
              />
            </div>
          ) : (
            <>
              <div className="overflow-x-auto">
                <TooltipProvider>
                  <Table className="min-w-[1800px]">
                    <TableHeader>
                      <TableRow>
                        <TableHead className="w-[240px]">文档标题</TableHead>
                        <TableHead className="w-[100px]">类型</TableHead>
                        <TableHead className="w-[120px]">解析引擎</TableHead>
                        <TableHead className="w-[280px]">状态</TableHead>
                        <TableHead className="w-[300px]">已绑定 Skill</TableHead>
                        <TableHead className="w-[80px]">总页数</TableHead>
                        <TableHead className="w-[80px]">OCR 页</TableHead>
                        <TableHead className="w-[90px]">失败页</TableHead>
                        <TableHead className="w-[210px]">操作</TableHead>
                      </TableRow>
                    </TableHeader>
                    <TableBody>
                      {paginatedDocs.map((record) => (
                        <TableRow key={record.doc_id} className="align-top">
                          <TableCell>
                            <Tooltip>
                              <TooltipTrigger asChild>
                                <div className="space-y-2">
                                  <span className="block max-w-[220px] truncate font-medium text-foreground">
                                    {record.doc_title}
                                  </span>
                                  <div className="text-badge text-muted-foreground">
                                    {record.version_label || "未填写版本"}{record.effective_date ? ` · ${record.effective_date}` : ""}
                                  </div>
                                </div>
                              </TooltipTrigger>
                              <TooltipContent>
                                <p className="font-mono text-xs">{record.doc_id}</p>
                              </TooltipContent>
                            </Tooltip>
                          </TableCell>
                          <TableCell>{record.doc_type}</TableCell>
                          <TableCell>
                            <Badge variant="outline" className="text-xs">
                              {STRATEGY_LABELS[record.parse_strategy || ""] || "—"}
                            </Badge>
                          </TableCell>
                          <TableCell>
                            <div className="flex flex-wrap gap-1">
                              <Badge variant="secondary" className="text-xs">{record.upload_status}</Badge>
                              <Tooltip>
                                <TooltipTrigger asChild>
                                  <span>
                                    <Badge
                                      variant={record.parse_status === "failed" ? "danger" : record.parse_status === "success" ? "success" : "secondary"}
                                      className="cursor-default text-xs"
                                    >
                                      {record.parse_status}
                                    </Badge>
                                  </span>
                                </TooltipTrigger>
                                {record.last_parse_error_text ? (
                                  <TooltipContent className="max-w-xs">
                                    <p className="text-xs">{record.last_parse_error_text}</p>
                                  </TooltipContent>
                                ) : null}
                              </Tooltip>
                              {/* Availability, not the raw `index_status`
                                  value: `ingest_deferred` is an internal token
                                  and must never reach the screen, and
                                  `success` alone would hide a degraded
                                  (ready_with_warnings) document. */}
                              <Tooltip>
                                <TooltipTrigger asChild>
                                  <span>
                                    <Badge
                                      variant={
                                        ingestStageBadge(record).tone === "failed"
                                          ? "danger"
                                          : ingestStageBadge(record).tone === "ready"
                                            ? "success"
                                            : ingestStageBadge(record).tone === "warning"
                                              ? "warning"
                                              : "secondary"
                                      }
                                      className="cursor-default text-xs"
                                      data-testid={`kb-availability-${ingestStageBadge(record).state}`}
                                    >
                                      {ingestStageBadge(record).label}
                                    </Badge>
                                  </span>
                                </TooltipTrigger>
                                {record.last_index_error_text || warningMessages(record).length > 0 ? (
                                  <TooltipContent className="max-w-xs">
                                    {record.last_index_error_text ? (
                                      <p className="text-xs">{record.last_index_error_text}</p>
                                    ) : null}
                                    {warningMessages(record).map((message) => (
                                      <p key={message} className="text-xs">{message}</p>
                                    ))}
                                  </TooltipContent>
                                ) : null}
                              </Tooltip>
                            </div>
                          </TableCell>
                          <TableCell>
                            {!record.bound_skills?.length ? (
                              <Badge variant="secondary" className="text-xs">未绑定</Badge>
                            ) : (
                              <div className="flex flex-wrap gap-1">
                                {record.bound_skills.map((skill) => (
                                  <Tooltip key={`${skill.skill_id}-${skill.skill_code}`}>
                                    <TooltipTrigger asChild>
                                      <span>
                                        <Badge variant="info" className="cursor-default text-xs">
                                          {skill.skill_name}
                                        </Badge>
                                      </span>
                                    </TooltipTrigger>
                                    <TooltipContent>
                                      <p>{skill.skill_id}</p>
                                    </TooltipContent>
                                  </Tooltip>
                                ))}
                              </div>
                            )}
                          </TableCell>
                          <TableCell>{record.total_pages ?? "—"}</TableCell>
                          <TableCell>{record.ocr_pages ?? "—"}</TableCell>
                          <TableCell>{record.parse_failed_pages ?? "—"}</TableCell>
                          <TableCell>
                            <div className="flex gap-2">
                              <Button
                                variant="outline"
                                size="sm"
                                onClick={() => {
                                  setPreviewDocId(record.doc_id);
                                  setPreviewOpen(true);
                                }}
                              >
                                <Eye className="mr-1 h-3 w-3" />
                                预览
                              </Button>
                              <Button
                                variant="outline"
                                size="sm"
                                disabled={isDocLocked(record) || !!docActionLoading[record.doc_id]}
                                onClick={() => void onDocumentAction(record.doc_id, "reparse")}
                              >
                                {docActionLoading[record.doc_id] === "reparse" ? (
                                  <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                                ) : null}
                                重解析
                              </Button>
                              {record.parse_status === "success" && record.index_status === "failed" ? (
                                <Button
                                  variant="outline"
                                  size="sm"
                                  disabled={isDocLocked(record) || !!docActionLoading[record.doc_id]}
                                  onClick={() => void onDocumentAction(record.doc_id, "reindex")}
                                >
                                  {docActionLoading[record.doc_id] === "reindex" ? (
                                    <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                                  ) : null}
                                  重建索引
                                </Button>
                              ) : null}
                            </div>
                          </TableCell>
                        </TableRow>
                      ))}
                    </TableBody>
                  </Table>
                </TooltipProvider>
              </div>

              <div className="border-t border-faint px-6 py-4">
                <DataTablePagination
                  page={docPage}
                  pageSize={docPageSize}
                  total={documents.length}
                  onPageChange={setDocPage}
                  onPageSizeChange={(pageSize) => {
                    setDocPageSize(pageSize);
                    setDocPage(1);
                  }}
                />
              </div>
            </>
          )}
        </PageSectionCard>
      </Main>

      <KbPreviewDrawer
        open={previewOpen}
        onOpenChange={setPreviewOpen}
        docId={previewDocId}
        document={documents.find((item) => item.doc_id === previewDocId)}
      />
    </>
  );
}

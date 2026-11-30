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
  canReprocessDocument,
  countByAvailability,
  warningMessages,
} from "@/lib/document-availability";
import { Header } from "@/components/layout/header";
import { KbPreviewDrawer } from "@/components/kb/KbPreviewDrawer";
import { PageHeader } from "@/components/shared/PageHeader";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";
import { DOCUMENT_TYPES } from "@/lib/document-types";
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
  fast: "快速读取",
  vlm_ocr: "按需识别图中文字",
  force_vlm_ocr: "逐页识别文字",
  mineru_table_first: "优先识别表格",
};

const PROCESSING_LABELS: Record<string, string> = {
  pending: "待处理", queued: "待处理", running: "处理中", processing: "处理中",
  success: "已识别", failed: "识别失败", partial: "部分内容已识别", uploaded: "已上传",
};

function documentStatusLabel(document: KbDocument): string {
  const status = ingestStageBadge(document);
  if (status.state === "deferred") return "等待恢复";
  if (status.state !== "processing") return status.label;
  const stage = document.latest_ingest_stage;
  if (document.latest_ingest_request_status !== "running" || (stage && stage !== "request_created")) return "处理中";
  const progress = document.parse_progress;
  if (progress && Number.isInteger(progress.total_pages) && progress.total_pages > 0
    && Number.isInteger(progress.recognized_pages) && progress.recognized_pages >= 0
    && progress.recognized_pages <= progress.total_pages) {
    return `已识别 ${progress.recognized_pages}/${progress.total_pages} 页`;
  }
  return "处理中";
}

// 列表接口返回整行文档记录，其中带可见范围层级；共享类型未声明，这里只在本页读取。
type KbTierKey = "system" | "department" | "personal";
function kbTierKey(document: KbDocument): KbTierKey {
  const tier = (document as KbDocument & { kb_tier?: string | null }).kb_tier;
  return tier === "department" || tier === "personal" ? tier : "system";
}
const KB_TIER_LABELS: Record<KbTierKey, string> = { system: "系统", department: "科室", personal: "个人" };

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
  // 首次加载失败不能显示成“还没有文档”；已加载过的列表在后续刷新失败时保留。
  const [docLoadState, setDocLoadState] = useState<"loading" | "ready" | "error">("loading");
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
  const [docQuery, setDocQuery] = useState("");
  const [tierFilter, setTierFilter] = useState<"all" | KbTierKey>("all");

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
    setDocLoadState((state) => (state === "ready" ? "ready" : "loading"));
    const attempts = 3;
    for (let i = 1; i <= attempts; i += 1) {
      try {
        const docs = await listKbDocuments();
        setDocuments(docs);
        setDocLoadState("ready");
        setLoadingDocs(false);
        return;
      } catch (error) {
        if (i < attempts) await sleep(350 * i);
      }
    }
    toast.error("知识文档暂时无法加载，请重试。");
    setDocLoadState((state) => (state === "ready" ? "ready" : "error"));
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
    if (uploadKbTier === "department" && !uploadDeptId) {
      toast.warning("请选择科室");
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
      toast.error("上传未完成，请检查文件后重试。");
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
      setDocActionLoading((prev) => ({ ...prev, [docId]: action }));
      try {
        setReparseGuard({
          docId,
          preflight: await reparseSupplementPreflight(docId, "kb_reparse"),
        });
      } catch (e) {
        toast.error("暂时无法检查正文版本，请重试。");
      } finally {
        setDocActionLoading((prev) => {
          const next = { ...prev };
          delete next[docId];
          return next;
        });
      }
      return;
    }
    setDocActionLoading((prev) => ({ ...prev, [docId]: action }));
    try {
      if (action === "reparse") {
        await reparseKbDocument(docId, proof);
        toast.success("已提交重新处理");
      } else {
        await reindexKbDocument(docId);
        toast.success("已提交重新准备检索");
      }
      await loadDocumentsOnly();
    } catch (error) {
      toast.error("资料处理未完成，请稍后重试。");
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
    // request is exactly what the paused mode exists to prevent, so reprocessing
    // must stay disabled until ingest is resumed.
    if (!canReprocessDocument(doc)) return true;
    return (
      doc.parse_status === "pending" ||
      doc.parse_status === "running" ||
      doc.index_status === "queued" ||
      doc.index_status === "running"
    );
  }

  const filteredDocs = useMemo(() => {
    const q = docQuery.trim().toLowerCase();
    return documents.filter((doc) => {
      if (tierFilter !== "all" && kbTierKey(doc) !== tierFilter) return false;
      return !q || (doc.doc_title || "").toLowerCase().includes(q);
    });
  }, [documents, docQuery, tierFilter]);
  // Paginate documents client-side
  const paginatedDocs = useMemo(() => {
    const start = (docPage - 1) * docPageSize;
    return filteredDocs.slice(start, start + docPageSize);
  }, [filteredDocs, docPage, docPageSize]);
  // Availability buckets, not raw status buckets. `deferred` gets its own count:
  // it holds `parse_status='pending'` by contract, so folding it into 处理中
  // would make a deliberately paused deployment look like a stuck queue.
  const availabilityCounts = useMemo(() => countByAvailability(documents), [documents]);
  const uploadFollowUp = [
    availabilityCounts.processing ? `${availabilityCounts.processing} 份处理中` : "",
    availabilityCounts.deferred ? `${availabilityCounts.deferred} 份等待恢复` : "",
    availabilityCounts.failed ? `${availabilityCounts.failed} 份需要修复` : "",
  ].filter(Boolean);
  const selectedFileNames = selectedFiles.slice(0, 3).map((file) => file.name);

  return (
    <>
      <Header />
      <Main className="space-y-6">
        <PageHeader title="知识库文档中心" breadcrumbs={[{ label: "资料库", href: "/library" }]}
          description="这里按系统、科室及早期共享的知识文档统计，资料库按文件统计，两处数量可能不同。" />
        {engineInfo && !engineInfo.vlm_ocr_enabled ? (
          <Alert>
            <Info className="h-4 w-4" />
            <AlertTitle>扫描件文字识别暂未启用</AlertTitle>
            <AlertDescription>
              已有可读文字的资料仍可处理。需要调整时可打开系统设置。
            </AlertDescription>
          </Alert>
        ) : null}

        <div className="grid gap-6 xl:grid-cols-[minmax(0,1.2fr)_360px]">
          <PageSectionCard
            title="文档上传"
            description="上传后可查看资料是否准备好。"
          >
            <div className="space-y-5 px-6 py-5">
              <form onSubmit={(e) => void handleUpload(e)} className="space-y-5">
                <div className="grid gap-4 md:grid-cols-2 mb-4">
                  <div className="space-y-1.5">
                    <label htmlFor="kb-upload-scope" className="text-badge text-muted-foreground">可见范围</label>
                    <Select value={uploadKbTier} onValueChange={(v) => { setUploadKbTier(v as "system" | "department" | "personal"); if (v !== "department") setUploadDeptId(""); }}>
                      <SelectTrigger id="kb-upload-scope" className="h-10"><SelectValue /></SelectTrigger>
                      <SelectContent>
                        <SelectItem value="system">系统（所有用户可读）</SelectItem>
                        <SelectItem value="department">科室（仅同科室可读）</SelectItem>
                        <SelectItem value="personal">个人（仅上传者可读）</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  {uploadKbTier === "department" ? (
                    <div className="space-y-1.5">
                      <label htmlFor="kb-upload-department" className="text-badge text-muted-foreground">上传到科室</label>
                      <Select value={uploadDeptId} onValueChange={setUploadDeptId}>
                        <SelectTrigger id="kb-upload-department" className="h-10" aria-invalid={!uploadDeptId}><SelectValue placeholder="选择科室" /></SelectTrigger>
                        <SelectContent>
                          {deptList.map((d) => (
                            <SelectItem key={d.department_id} value={d.department_id}>{d.name}</SelectItem>
                          ))}
                        </SelectContent>
                      </Select>
                      {!uploadDeptId ? <p className="text-xs text-danger-fg">请选择科室</p> : null}
                    </div>
                  ) : null}
                </div>
                <div className="grid gap-4 md:grid-cols-3">
                  <div className="space-y-1.5">
                    <label htmlFor="kb-upload-doc-type" className="text-badge text-muted-foreground">文档类型</label>
                    <Select value={uploadDocType} onValueChange={(value) => setUploadDocType(value as "guideline" | "paper" | "consensus" | "policy")}>
                      <SelectTrigger id="kb-upload-doc-type" className="h-10">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="guideline">指南</SelectItem>
                        <SelectItem value="paper">文献</SelectItem>
                        <SelectItem value="consensus">共识</SelectItem>
                        <SelectItem value="policy">医保政策</SelectItem>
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
                        可上传 PDF、Word（DOC、DOCX）、TXT、Markdown 和 RTF 文件。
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
                      <Button type="submit" className="w-full" disabled={uploading || (uploadKbTier === "department" && !uploadDeptId)}>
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
                title="文件识别设置"
                description="这里的默认设置供其他场景使用，本页上传的文档有自己的处理方式。"
              >
                <div className="space-y-4 px-6 py-5">
                  <p className="text-sm text-muted-foreground">本页上传的文档优先识别表格。改动默认设置后，已上传的文档仍需重新处理才能更新。</p>
                  <AdminTechnicalDetails>
                    <p>默认识别方式：{STRATEGY_LABELS[engineInfo.default_engine] || "暂未记录"}</p>
                    <p>文字识别服务：{engineInfo.ocr_provider_label || "未记录"}</p>
                    <p>文字识别状态：{engineInfo.vlm_ocr_enabled ? "已启用" : "未启用"}</p>
                  </AdminTechnicalDetails>
                  <Button variant="outline" size="sm" asChild>
                    <Link href="/admin-settings">
                      <FileSearch className="mr-2 h-4 w-4" />
                      打开系统设置
                    </Link>
                  </Button>
                </div>
              </PageSectionCard>
            ) : (
              <PageSectionCard title="文件识别设置" description="正在读取设置…">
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
                    上传后可查看处理进度
                  </div>
                  <p className="mt-2 text-caption-light leading-6 text-muted-foreground">
                    准备好的文档可供能力引用。处理失败时可从列表重试。
                  </p>
                </div>
                <div className="rounded-2xl border border-faint bg-secondary px-4 py-4">
                  <div className="flex items-center gap-2 text-caption font-medium text-foreground">
                    <ShieldAlert className="h-4 w-4 text-muted-foreground" />
                    引用前先确认版本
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
          description={uploadFollowUp.join(" · ") || undefined}
          action={(
            <Button variant="outline" size="sm" onClick={() => void loadDocumentsOnly()} disabled={loadingDocs}>
              {loadingDocs ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <RefreshCcw className="mr-2 h-4 w-4" />}
              刷新文档
            </Button>
          )}
        >
          {docLoadState === "loading" ? (
            <SectionSkeleton rows={6} variant="table" />
          ) : docLoadState === "error" ? (
            <div className="px-6 py-6">
              <EmptyState
                icon={<ShieldAlert className="h-10 w-10" />}
                title="文档列表没有加载出来"
                description="请再试一次。如果仍然失败，稍后再刷新。"
                action={(
                  <Button variant="outline" size="sm" onClick={() => void loadDocumentsOnly()} disabled={loadingDocs}>
                    {loadingDocs ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <RefreshCcw className="mr-2 h-4 w-4" />}
                    重试
                  </Button>
                )}
              />
            </div>
          ) : documents.length === 0 ? (
            <div className="px-6 py-6">
              <EmptyState
                icon={<FileClock className="h-10 w-10" />}
                title="知识库里还没有文档"
                description="上传后可在这里查看文档是否已准备好，以及哪些能力会用到它。"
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
              <div className="flex flex-wrap items-center gap-3 border-b border-faint px-6 py-4">
                <Input
                  value={docQuery}
                  onChange={(event) => {
                    setDocQuery(event.target.value);
                    setDocPage(1);
                  }}
                  placeholder="搜索文档标题"
                  aria-label="搜索文档标题"
                  className="h-9 max-w-xs"
                />
                <Select
                  value={tierFilter}
                  onValueChange={(value) => {
                    setTierFilter(value as "all" | KbTierKey);
                    setDocPage(1);
                  }}
                >
                  <SelectTrigger className="h-9 w-[140px]" aria-label="按可见范围筛选">
                    <SelectValue />
                  </SelectTrigger>
                  <SelectContent>
                    <SelectItem value="all">全部范围</SelectItem>
                    <SelectItem value="system">系统</SelectItem>
                    <SelectItem value="department">科室</SelectItem>
                  </SelectContent>
                </Select>
              </div>
              {filteredDocs.length === 0 ? (
                <div className="px-6 py-6">
                  <EmptyState
                    icon={<FileSearch className="h-10 w-10" />}
                    title="没有符合条件的文档"
                    description="换个标题或范围再看。"
                    action={(
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => {
                          setDocQuery("");
                          setTierFilter("all");
                          setDocPage(1);
                        }}
                      >
                        清除筛选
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
                        <TableHead className="w-[90px]">可见范围</TableHead>
                        <TableHead className="w-[120px]">识别方式</TableHead>
                        <TableHead className="w-[280px]">状态</TableHead>
                        <TableHead className="w-[300px]">被能力引用</TableHead>
                        <TableHead className="w-[80px]">总页数</TableHead>
                        <TableHead className="w-[80px]">识别页</TableHead>
                        <TableHead className="w-[90px]">未识别页</TableHead>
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
                                <p className="text-xs">{record.doc_title}</p>
                              </TooltipContent>
                            </Tooltip>
                          </TableCell>
                          <TableCell>{DOCUMENT_TYPES.find(type => type.value === record.doc_type)?.label ?? "其他"}</TableCell>
                          <TableCell>{KB_TIER_LABELS[kbTierKey(record)]}</TableCell>
                          <TableCell>
                            <Badge variant="outline" className="text-xs">
                              {STRATEGY_LABELS[record.parse_strategy || ""] || "—"}
                            </Badge>
                          </TableCell>
                          <TableCell>
                            <div className="flex flex-wrap gap-1">
                              <Badge variant="secondary" className="text-xs">{PROCESSING_LABELS[record.upload_status] ?? "上传状态待确认"}</Badge>
                              <Badge variant={record.parse_status === "failed" ? "danger" : "secondary"} className="text-xs">
                                {PROCESSING_LABELS[record.parse_status] ?? "识别状态待确认"}
                              </Badge>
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
                                      {documentStatusLabel(record)}
                                    </Badge>
                                  </span>
                                </TooltipTrigger>
                                {record.last_index_error_text || warningMessages(record).length > 0 ? (
                                  <TooltipContent className="max-w-xs">
                                    {record.last_index_error_text && (
                                      <p className="text-xs">准备检索时遇到问题，可从列表重试。</p>
                                    )}
                                    {warningMessages(record).map((message) => (
                                      <p key={message} className="text-xs">{record.ingest_warning_codes?.includes(message) ? "部分内容待核对，请查看原件。" : message}</p>
                                    ))}
                                  </TooltipContent>
                                ) : null}
                              </Tooltip>
                            </div>
                            {record.last_parse_error_text || record.last_index_error_text ? (
                              <AdminTechnicalDetails className="mt-2">
                                <p>文档编号：{record.doc_id}</p>
                                {record.last_parse_error_text && <p className="break-all">{record.last_parse_error_text}</p>}
                                {record.last_index_error_text && <p className="break-all">{record.last_index_error_text}</p>}
                              </AdminTechnicalDetails>
                            ) : null}
                          </TableCell>
                          <TableCell>
                            {!record.bound_skills?.length ? (
                              <Badge variant="secondary" className="text-xs">暂无引用</Badge>
                            ) : (
                              <div className="flex flex-wrap gap-1">
                                {record.bound_skills.map((skill) => (
                                  <Badge key={skill.skill_id} variant="info" className="text-xs">{skill.skill_name}</Badge>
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
                                重新处理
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
                                  重新准备检索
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
                  total={filteredDocs.length}
                  onPageChange={setDocPage}
                  onPageSizeChange={(pageSize) => {
                    setDocPageSize(pageSize);
                    setDocPage(1);
                  }}
                />
              </div>
              </>
              )}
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
      {/* 重新处理先检查正文补录版本，确认后才提交。这个确认框原先误写在 useMemo 里从未渲染，按钮点了没反应。 */}
      <ReparseGuardDialog
        preflight={reparseGuard?.preflight || null}
        onCancel={() => setReparseGuard(null)}
        onConfirm={() => {
          const guard = reparseGuard;
          if (!guard) return;
          setReparseGuard(null);
          void onDocumentAction(guard.docId, "reparse", guard.preflight);
        }}
      />
    </>
  );
}

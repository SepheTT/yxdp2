"use client";

import { useEffect, useMemo, useState } from "react";
import {
  Eye,
  FileClock,
  FileSearch,
  Info,
  Loader2,
  RefreshCcw,
  Settings2,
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
  PdfParseEngineHealthReport,
  DepartmentItem,
  checkPdfParseEngineHealth,
  getPdfParseEngine,
  listKbDocuments,
  listDepartments,
  reindexKbDocument,
  reparseKbDocument,
  updatePdfParseEngine,
  uploadKbLibraryDocuments,
} from "@/lib/api";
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
  vlm_ocr: "GLM-OCR（选择性）",
  force_vlm_ocr: "智谱 OCR（强制全页）",
};

const HEALTH_BLOCKER_LABELS: Record<string, string> = {
  default_engine_not_force_vlm_ocr: "默认引擎不是强制全页 OCR",
  router_disabled: "PDF 解析路由未启用",
  vlm_ocr_disabled: "VLM OCR 未启用",
  internal_token_missing: "内部 OCR token 未配置",
  api_base_missing: "OCR API Base 未配置",
  live_probe_failed: "实时探测失败",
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
        "flex min-h-[38px] items-center justify-between gap-2 rounded-md border px-2 py-1 shadow-sm backdrop-blur",
        tone === "success"
          ? "border-success-border/60 bg-success-bg/60"
          : tone === "danger"
            ? "border-danger-border/60 bg-danger-bg/60"
            : "border-border-faint bg-background/80",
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
  const [savingEngine, setSavingEngine] = useState(false);
  const [checkingEngine, setCheckingEngine] = useState(false);
  const [engineHealth, setEngineHealth] = useState<PdfParseEngineHealthReport | null>(null);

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

  async function handleEngineChange(engine: string): Promise<void> {
    if (engine === "force_vlm_ocr") {
      if (!confirm("切换到智谱 OCR（强制全页）\n\n系统会把 PDF 每一页都发送至智谱 OCR，不再因为文本层存在而跳过 OCR；若 OCR 未配置或部分页面失败，将失败闭环而不是退回文本层。\n\n此设置同时影响知识库新文档和新建的病例分析任务。\n\n确认切换？")) {
        return;
      }
    } else if (engine === "vlm_ocr") {
      if (!confirm("切换到 GLM-OCR（在线模式）\n\n系统会先读取 PDF 文本层，仅将低文本页发送至智谱 OCR API，支持最多 100 个 OCR 页。\n\n此设置同时影响知识库新文档和新建的分析任务。\n\n确认切换？")) {
        return;
      }
    }
    setSavingEngine(true);
    setEngineHealth(null);
    try {
      const info = await updatePdfParseEngine(engine);
      setEngineInfo(info);
      const effectiveEngine = info.default_engine;
      if (effectiveEngine === engine) {
        toast.success(`默认解析引擎已切换为 ${STRATEGY_LABELS[effectiveEngine] || effectiveEngine}`);
      } else {
        toast.warning(
          `设置已保存，但当前实际生效为 ${STRATEGY_LABELS[effectiveEngine] || effectiveEngine}`
        );
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "切换失败");
    } finally {
      setSavingEngine(false);
    }
  }

  async function handleEngineHealthCheck(): Promise<void> {
    setCheckingEngine(true);
    try {
      const report = await checkPdfParseEngineHealth(true);
      setEngineHealth(report);
      if (report.decision.ready_for_force_vlm_ocr) {
        toast.success("智谱 OCR live probe 通过");
      } else {
        const firstReason = report.decision.blocking_reasons[0];
        toast.error(firstReason ? (HEALTH_BLOCKER_LABELS[firstReason] || firstReason) : "智谱 OCR 尚未就绪");
      }
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "OCR 探测失败");
    } finally {
      setCheckingEngine(false);
    }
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

  async function onDocumentAction(docId: string, action: "reparse" | "reindex"): Promise<void> {
    setDocActionLoading((prev) => ({ ...prev, [docId]: action }));
    try {
      if (action === "reparse") {
        await reparseKbDocument(docId);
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
    return (
      doc.parse_status === "pending" ||
      doc.parse_status === "running" ||
      doc.index_status === "queued" ||
      doc.index_status === "running"
    );
  }

  // Paginate documents client-side
  const paginatedDocs = useMemo(() => {
    const start = (docPage - 1) * docPageSize;
    return documents.slice(start, start + docPageSize);
  }, [documents, docPage, docPageSize]);
  const readyCount = useMemo(
    () => documents.filter((doc) => doc.parse_status === "success" && doc.index_status === "success").length,
    [documents],
  );
  const processingCount = useMemo(
    () => documents.filter((doc) => ["pending", "running", "queued"].includes(doc.parse_status) || ["queued", "running"].includes(doc.index_status)).length,
    [documents],
  );
  const failedCount = useMemo(
    () => documents.filter((doc) => doc.parse_status === "failed" || doc.index_status === "failed").length,
    [documents],
  );
  const boundCount = useMemo(
    () => documents.filter((doc) => (doc.bound_skill_count || doc.bound_skills?.length || 0) > 0).length,
    [documents],
  );
  const selectedFileNames = selectedFiles.slice(0, 3).map((file) => file.name);

  return (
    <>
      <Header breadcrumbs={[{ label: "管理", href: "/skills" }, { label: "知识库" }]} />
      <Main className="space-y-6">
        <section className="overflow-hidden rounded-2xl border border-border-faint shadow-sm">
          <div className="bg-[radial-gradient(circle_at_top_left,rgba(8,145,178,0.08),transparent_36%),linear-gradient(135deg,hsl(var(--card)),hsl(var(--muted)))] px-4 py-3">
            <div className="flex flex-col gap-2.5 xl:flex-row xl:items-center xl:justify-between">
              <div className="flex min-w-0 flex-wrap items-center gap-2">
                <h1 className="text-[23px] font-semibold tracking-tight text-foreground">知识库文档中心</h1>
                <Badge variant="secondary" className="bg-background/80">
                  默认引擎 {engineInfo ? STRATEGY_LABELS[engineInfo.default_engine] || engineInfo.default_engine : "读取中"}
                </Badge>
                {selectedFiles.length > 0 ? (
                  <Badge variant="warning" className="bg-background/80">待上传 {selectedFiles.length} 份</Badge>
                ) : null}
              </div>

              <div className="grid gap-1.5 sm:grid-cols-2 xl:min-w-[608px] xl:grid-cols-4">
                <MetricCard
                  label="已可检索"
                  value={String(readyCount)}
                  hint="解析和索引都成功，适合直接绑定到 Skill。"
                  tone="success"
                />
                <MetricCard
                  label="处理中"
                  value={String(processingCount)}
                  hint="仍在解析或索引，建议先观察队列进度。"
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
                  hint="至少已和一个 Skill 建立引用关系。"
                />
              </div>
            </div>
          </div>
        </section>

        {engineInfo && !engineInfo.vlm_ocr_enabled ? (
          <Alert>
            <Info className="h-4 w-4" />
            <AlertTitle>GLM-OCR 当前未配置</AlertTitle>
            <AlertDescription>
              你仍然可以继续使用当前可用的解析方式；启用线上 OCR 后这里会自动开放切换入口。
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

                <div className="rounded-2xl border border-dashed border-border-faint bg-secondary px-5 py-5">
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
                title="PDF 解析配置"
                description="影响新上传文档与新建审核任务，不影响历史文档记录的解析引擎。"
              >
                <div className="space-y-4 px-6 py-5">
                  <div className="space-y-2">
                    <div className="text-badge text-muted-foreground">默认解析引擎</div>
                    <Select
                      value={engineInfo.default_engine}
                      onValueChange={(value) => void handleEngineChange(value)}
                      disabled={savingEngine}
                    >
                      <SelectTrigger className="h-10">
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="fast">Fast（文本层，无 OCR）</SelectItem>
                        <SelectItem value="vlm_ocr" disabled={!engineInfo.vlm_ocr_enabled}>
                          GLM-OCR（选择性在线）{!engineInfo.vlm_ocr_enabled ? " — 未配置" : ""}
                        </SelectItem>
                        <SelectItem
                          value="force_vlm_ocr"
                          disabled={!engineInfo.vlm_ocr_enabled || engineInfo.vlm_ocr_internal_token_configured === false}
                        >
                          智谱 OCR（强制全页）
                          {!engineInfo.vlm_ocr_enabled || engineInfo.vlm_ocr_internal_token_configured === false ? " — 未配置" : ""}
                        </SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div className="rounded-2xl border border-border-faint bg-secondary px-4 py-4 text-caption-light leading-6 text-muted-foreground">
                    <div className="flex items-center gap-2 text-caption font-medium text-foreground">
                      <Settings2 className="h-4 w-4 text-muted-foreground" />
                      切换说明
                    </div>
                    <p className="mt-2">
                      Fast 只读取 PDF 文本层，不识别扫描件；GLM-OCR（选择性）只将低文本页送线上 OCR；智谱 OCR（强制全页）会把每一页都送 OCR，失败时不会退回文本层。已有文档若要切换策略，仍需在文档表里手动触发重解析。
                    </p>
                    {savingEngine ? (
                      <div className="mt-3 flex items-center gap-2 text-badge text-muted-foreground">
                        <Loader2 className="h-4 w-4 animate-spin" />
                        正在保存配置...
                      </div>
                    ) : null}
                  </div>
                  <div className="rounded-2xl border border-border-faint bg-background px-4 py-4">
                    <div className="flex flex-col gap-3 sm:flex-row sm:items-center sm:justify-between">
                      <div className="min-w-0">
                        <div className="text-caption font-medium text-foreground">智谱 OCR 可用性</div>
                        <p className="mt-1 text-caption-light leading-6 text-muted-foreground">
                          使用合成 PDF 执行一次强制全页 OCR 探测，仅返回页数、状态和安全枚举。
                        </p>
                      </div>
                      <Button
                        variant="outline"
                        size="sm"
                        onClick={() => void handleEngineHealthCheck()}
                        disabled={checkingEngine || savingEngine}
                      >
                        {checkingEngine ? <Loader2 className="mr-2 h-4 w-4 animate-spin" /> : <FileSearch className="mr-2 h-4 w-4" />}
                        测试智谱 OCR
                      </Button>
                    </div>
                    {engineHealth ? (
                      <div
                        className={[
                          "mt-4 rounded-xl border px-3 py-3",
                          engineHealth.decision.ready_for_force_vlm_ocr
                            ? "border-success-border/60 bg-success-bg/60"
                            : "border-danger-border/60 bg-danger-bg/60",
                        ].join(" ")}
                      >
                        <div className="flex flex-wrap items-center gap-2">
                          <Badge variant={engineHealth.decision.ready_for_force_vlm_ocr ? "success" : "danger"}>
                            {engineHealth.decision.ready_for_force_vlm_ocr ? "可用" : "未就绪"}
                          </Badge>
                          <span className="text-caption font-medium text-foreground">
                            {engineHealth.live_probe.ran
                              ? `live probe: ${engineHealth.live_probe.parse_status || "unknown"}`
                              : "live probe 未执行"}
                          </span>
                        </div>
                        <div className="mt-3 grid grid-cols-2 gap-2">
                          <MetricCard
                            label="OCR 页"
                            value={`${engineHealth.live_probe.ocr_pages}/${engineHealth.live_probe.total_pages}`}
                            hint="合成 PDF 中完成 OCR 的页数"
                            tone={engineHealth.live_probe.passed ? "success" : "default"}
                          />
                          <MetricCard
                            label="失败页"
                            value={`${engineHealth.live_probe.failed_pages}`}
                            hint="强制 OCR 失败页数"
                            tone={engineHealth.live_probe.failed_pages > 0 ? "danger" : "default"}
                          />
                        </div>
                        {engineHealth.live_probe.parse_sources.length ? (
                          <div className="mt-3 text-caption-light text-muted-foreground">
                            sources: {engineHealth.live_probe.parse_sources.join(", ")}
                          </div>
                        ) : null}
                        {engineHealth.decision.blocking_reasons.length ? (
                          <div className="mt-3 flex flex-wrap gap-2">
                            {engineHealth.decision.blocking_reasons.map((reason) => (
                              <Badge key={reason} variant="warning">
                                {HEALTH_BLOCKER_LABELS[reason] || reason}
                              </Badge>
                            ))}
                          </div>
                        ) : null}
                      </div>
                    ) : null}
                  </div>
                </div>
              </PageSectionCard>
            ) : (
              <PageSectionCard title="PDF 解析配置" description="读取设置接口中。">
                <SectionSkeleton rows={3} variant="list" />
              </PageSectionCard>
            )}

            <PageSectionCard
              title="入库提醒"
              description="上传前后关注这些要点，可以让知识文档更快进入可用状态。"
            >
              <div className="space-y-4 px-6 py-5">
                <div className="rounded-2xl border border-border-faint bg-secondary px-4 py-4">
                  <div className="flex items-center gap-2 text-caption font-medium text-foreground">
                    <FileSearch className="h-4 w-4 text-muted-foreground" />
                    建议先观察解析状态
                  </div>
                  <p className="mt-2 text-caption-light leading-6 text-muted-foreground">
                    解析和索引都成功后，文档才更适合用于检索和绑定。失败文档可以在下方直接加入重解析或重建索引队列。
                  </p>
                </div>
                <div className="rounded-2xl border border-border-faint bg-secondary px-4 py-4">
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
                                  <Badge
                                    variant={record.parse_status === "failed" ? "danger" : record.parse_status === "success" ? "success" : "secondary"}
                                    className="cursor-default text-xs"
                                  >
                                    {record.parse_status}
                                  </Badge>
                                </TooltipTrigger>
                                {record.last_parse_error_text ? (
                                  <TooltipContent className="max-w-xs">
                                    <p className="text-xs">{record.last_parse_error_text}</p>
                                  </TooltipContent>
                                ) : null}
                              </Tooltip>
                              <Tooltip>
                                <TooltipTrigger asChild>
                                  <Badge
                                    variant={record.index_status === "failed" ? "danger" : record.index_status === "success" ? "success" : "secondary"}
                                    className="cursor-default text-xs"
                                  >
                                    {record.index_status}
                                  </Badge>
                                </TooltipTrigger>
                                {record.last_index_error_text ? (
                                  <TooltipContent className="max-w-xs">
                                    <p className="text-xs">{record.last_index_error_text}</p>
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
                                      <Badge variant="info" className="cursor-default text-xs">
                                        {skill.skill_name}
                                      </Badge>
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

              <div className="border-t border-border-faint px-6 py-4">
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
      />
    </>
  );
}

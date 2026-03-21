"use client";

import { useEffect, useMemo, useState } from "react";
import { Info, Loader2, Settings2 } from "lucide-react";
import { cn } from "@/lib/utils";
import { Button } from "@/components/ui/button";
import { Card, CardContent, CardHeader, CardTitle } from "@/components/ui/card";
import { Input } from "@/components/ui/input";
import { Badge } from "@/components/ui/badge";
import { Alert, AlertDescription } from "@/components/ui/alert";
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
import { DataTablePagination } from "@/components/ui/data-table-pagination";
import { toast } from "sonner";
import {
  KbDocument,
  PdfParseEngineInfo,
  getPdfParseEngine,
  listKbDocuments,
  reindexKbDocument,
  reparseKbDocument,
  updatePdfParseEngine,
  uploadKbDocuments,
} from "@/lib/api";
import { Header } from "@/components/layout/header";
import { Main } from "@/components/layout/main";

const STRATEGY_LABELS: Record<string, string> = {
  opendataloader: "OpenDataLoader",
  vlm_ocr: "GLM-OCR",
  legacy: "Legacy",
};

export default function KbPage(): JSX.Element {
  // Upload form state
  const [uploadDocType, setUploadDocType] = useState<"guideline" | "paper" | "consensus">("guideline");
  const [uploadVersionLabel, setUploadVersionLabel] = useState("");
  const [uploadEffectiveDate, setUploadEffectiveDate] = useState("");
  const [selectedFiles, setSelectedFiles] = useState<File[]>([]);

  const [documents, setDocuments] = useState<KbDocument[]>([]);
  const [loadingDocs, setLoadingDocs] = useState(false);
  const [uploading, setUploading] = useState(false);
  const [docActionLoading, setDocActionLoading] = useState<Record<string, string>>({});

  // PDF parse engine settings
  const [engineInfo, setEngineInfo] = useState<PdfParseEngineInfo | null>(null);
  const [savingEngine, setSavingEngine] = useState(false);

  // Pagination state for doc table
  const [docPage, setDocPage] = useState(1);
  const [docPageSize, setDocPageSize] = useState(10);

  useEffect(() => {
    void loadAll();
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
    if (engine === "vlm_ocr") {
      if (!confirm("切换到 GLM-OCR（在线模式）\n\nGLM-OCR 将使用内部 VLM API 对 PDF 页面进行 OCR 解析。每页产生一次 API 调用。\n\n此设置同时影响知识库新文档和新建的病例审核。\n\n确认切换？")) {
        return;
      }
    }
    setSavingEngine(true);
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

  async function handleUpload(e: React.FormEvent): Promise<void> {
    e.preventDefault();
    if (!selectedFiles.length) {
      toast.warning("请先选择文档文件");
      return;
    }
    setUploading(true);
    try {
      const result = await uploadKbDocuments({
        files: selectedFiles,
        doc_type: uploadDocType,
        version_label: uploadVersionLabel.trim() || undefined,
        effective_date: uploadEffectiveDate || undefined,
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

  return (
    <>
      <Header breadcrumbs={[{ label: "管理", href: "/skills" }, { label: "知识库" }]} />
      <Main>
        <div className="flex flex-col gap-4 w-full">
          {/* PDF Parse Engine Settings */}
          {engineInfo && (
            <Card>
              <CardHeader>
                <CardTitle className="flex items-center gap-2">
                  <Settings2 className="h-4 w-4" />
                  PDF 解析配置
                </CardTitle>
              </CardHeader>
              <CardContent>
                <p className="text-sm text-muted-foreground mb-3">
                  影响后续新上传的 PDF 和新建的病例审核；已有文档重解析仍按文档自身记录的解析引擎执行。
                </p>
                <div className="flex items-center gap-3">
                  <Select
                    value={engineInfo.default_engine}
                    onValueChange={(v) => void handleEngineChange(v)}
                    disabled={savingEngine}
                  >
                    <SelectTrigger className="w-[240px]">
                      <SelectValue />
                    </SelectTrigger>
                    <SelectContent>
                      <SelectItem value="legacy">Legacy（默认）</SelectItem>
                      <SelectItem value="opendataloader">OpenDataLoader（本地，需 Java；病例审核将降级为默认解析器）</SelectItem>
                      <SelectItem value="vlm_ocr" disabled={!engineInfo.vlm_ocr_enabled}>
                        GLM-OCR（在线）{!engineInfo.vlm_ocr_enabled && " — 未配置"}
                      </SelectItem>
                    </SelectContent>
                  </Select>
                  {savingEngine && <Loader2 className="h-4 w-4 animate-spin" />}
                </div>
              </CardContent>
            </Card>
          )}

          {/* Upload Card */}
          <Card>
            <CardHeader>
              <CardTitle>文档上传</CardTitle>
            </CardHeader>
            <CardContent>
              <form onSubmit={(e) => void handleUpload(e)}>
                <div className="grid grid-cols-1 sm:grid-cols-2 md:grid-cols-3 gap-4">
                  <div>
                    <label className="text-sm font-medium mb-1.5 block">文档类型</label>
                    <Select value={uploadDocType} onValueChange={(v) => setUploadDocType(v as "guideline" | "paper" | "consensus")}>
                      <SelectTrigger>
                        <SelectValue />
                      </SelectTrigger>
                      <SelectContent>
                        <SelectItem value="guideline">指南 guideline</SelectItem>
                        <SelectItem value="paper">文献 paper</SelectItem>
                        <SelectItem value="consensus">共识 consensus</SelectItem>
                      </SelectContent>
                    </Select>
                  </div>
                  <div>
                    <label className="text-sm font-medium mb-1.5 block">版本号</label>
                    <Input
                      placeholder="可选"
                      value={uploadVersionLabel}
                      onChange={(e) => setUploadVersionLabel(e.target.value)}
                    />
                  </div>
                  <div>
                    <label className="text-sm font-medium mb-1.5 block">生效日期</label>
                    <Input
                      type="date"
                      value={uploadEffectiveDate}
                      onChange={(e) => setUploadEffectiveDate(e.target.value)}
                    />
                  </div>
                  <div className="sm:col-span-2">
                    <label className="text-sm font-medium mb-1.5 block">
                      上传文件 <span className="text-destructive">*</span>
                    </label>
                    <input
                      type="file"
                      accept=".pdf,.doc,.docx,.txt,.md,.rtf"
                      multiple
                      className="text-sm"
                      onChange={(event) => {
                        const files = event.target.files ? Array.from(event.target.files) : [];
                        setSelectedFiles(files);
                      }}
                    />
                  </div>
                  <div className="flex items-end">
                    <Button type="submit" className="w-full" disabled={uploading}>
                      {uploading && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                      上传文档
                    </Button>
                  </div>
                </div>
              </form>
            </CardContent>
          </Card>

          {/* Documents List Card */}
          <Card>
            <CardHeader className="flex flex-row items-center justify-between space-y-0">
              <CardTitle>知识库文档列表（{documents.length}）</CardTitle>
              <Button variant="outline" onClick={() => void loadDocumentsOnly()} disabled={loadingDocs}>
                {loadingDocs && <Loader2 className="mr-2 h-4 w-4 animate-spin" />}
                刷新文档
              </Button>
            </CardHeader>
            <CardContent>
              {loadingDocs ? (
                <div className="flex justify-center py-12">
                  <Loader2 className="h-5 w-5 animate-spin text-muted-foreground" />
                </div>
              ) : documents.length === 0 ? (
                <div className="flex justify-center py-12 text-sm text-muted-foreground">
                  暂无文档，点击"刷新文档"重试
                </div>
              ) : (
                <>
                  <div className="overflow-x-auto">
                    <Table className="text-sm min-w-[1800px]">
                      <TableHeader>
                        <TableRow>
                          <TableHead className="w-[220px]">文档标题</TableHead>
                          <TableHead className="w-[100px]">类型</TableHead>
                          <TableHead className="w-[100px]">解析引擎</TableHead>
                          <TableHead className="w-[260px]">状态</TableHead>
                          <TableHead className="w-[280px]">已绑定 Skill</TableHead>
                          <TableHead className="w-[70px]">总页数</TableHead>
                          <TableHead className="w-[70px]">OCR页</TableHead>
                          <TableHead className="w-[70px]">失败页</TableHead>
                          <TableHead className="w-[200px]">操作</TableHead>
                        </TableRow>
                      </TableHeader>
                      <TableBody>
                        {paginatedDocs.map((record) => (
                          <TableRow key={record.doc_id}>
                            <TableCell>
                              <TooltipProvider>
                                <Tooltip>
                                  <TooltipTrigger asChild>
                                    <span className="cursor-default truncate block max-w-[200px]">{record.doc_title}</span>
                                  </TooltipTrigger>
                                  <TooltipContent>
                                    <p className="font-mono text-xs">{record.doc_id}</p>
                                  </TooltipContent>
                                </Tooltip>
                              </TooltipProvider>
                            </TableCell>
                            <TableCell>{record.doc_type}</TableCell>
                            <TableCell>
                              <Badge variant="outline" className="text-xs">
                                {STRATEGY_LABELS[record.parse_strategy || ""] || "—"}
                              </Badge>
                            </TableCell>
                            <TableCell>
                              <TooltipProvider>
                                <div className="flex flex-wrap gap-1">
                                  <Badge variant="secondary" className="text-xs">{record.upload_status}</Badge>
                                  <Tooltip>
                                    <TooltipTrigger asChild>
                                      <Badge
                                        variant={record.parse_status === "failed" ? "destructive" : "secondary"}
                                        className="text-xs cursor-default"
                                      >
                                        {record.parse_status}
                                      </Badge>
                                    </TooltipTrigger>
                                    {record.last_parse_error_text && (
                                      <TooltipContent className="max-w-xs">
                                        <p className="text-xs">{record.last_parse_error_text}</p>
                                      </TooltipContent>
                                    )}
                                  </Tooltip>
                                  <Tooltip>
                                    <TooltipTrigger asChild>
                                      <Badge
                                        variant={record.index_status === "failed" ? "destructive" : "secondary"}
                                        className="text-xs cursor-default"
                                      >
                                        {record.index_status}
                                      </Badge>
                                    </TooltipTrigger>
                                    {record.last_index_error_text && (
                                      <TooltipContent className="max-w-xs">
                                        <p className="text-xs">{record.last_index_error_text}</p>
                                      </TooltipContent>
                                    )}
                                  </Tooltip>
                                </div>
                              </TooltipProvider>
                            </TableCell>
                            <TableCell>
                              {!record.bound_skills?.length ? (
                                <Badge variant="secondary" className="text-xs">未绑定</Badge>
                              ) : (
                                <TooltipProvider>
                                  <div className="flex flex-wrap gap-1">
                                    {record.bound_skills.map((skill) => (
                                      <Tooltip key={`${skill.skill_id}-${skill.skill_code}`}>
                                        <TooltipTrigger asChild>
                                          <Badge variant="secondary" className="text-xs border-blue-200 bg-blue-50 text-blue-700 cursor-default">
                                            {skill.skill_name}
                                          </Badge>
                                        </TooltipTrigger>
                                        <TooltipContent>
                                          <p>{skill.skill_id}</p>
                                        </TooltipContent>
                                      </Tooltip>
                                    ))}
                                  </div>
                                </TooltipProvider>
                              )}
                            </TableCell>
                            <TableCell>{record.total_pages}</TableCell>
                            <TableCell>{record.ocr_pages}</TableCell>
                            <TableCell>{record.parse_failed_pages}</TableCell>
                            <TableCell>
                              <div className="flex gap-2">
                                <Button
                                  variant="outline"
                                  size="sm"
                                  disabled={isDocLocked(record) || !!docActionLoading[record.doc_id]}
                                  onClick={() => void onDocumentAction(record.doc_id, "reparse")}
                                >
                                  {docActionLoading[record.doc_id] === "reparse" && (
                                    <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                                  )}
                                  重解析
                                </Button>
                                {record.parse_status === "success" && record.index_status === "failed" && (
                                  <Button
                                    variant="outline"
                                    size="sm"
                                    disabled={isDocLocked(record) || !!docActionLoading[record.doc_id]}
                                    onClick={() => void onDocumentAction(record.doc_id, "reindex")}
                                  >
                                    {docActionLoading[record.doc_id] === "reindex" && (
                                      <Loader2 className="mr-1 h-3 w-3 animate-spin" />
                                    )}
                                    重建索引
                                  </Button>
                                )}
                              </div>
                            </TableCell>
                          </TableRow>
                        ))}
                      </TableBody>
                    </Table>
                  </div>
                  <DataTablePagination
                    page={docPage}
                    pageSize={docPageSize}
                    total={documents.length}
                    onPageChange={setDocPage}
                    onPageSizeChange={(ps) => { setDocPageSize(ps); setDocPage(1); }}
                  />
                </>
              )}
            </CardContent>
          </Card>
        </div>
      </Main>
    </>
  );
}

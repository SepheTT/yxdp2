"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { AlertCircle, CornerDownRight, Download, FileText, Loader2 } from "lucide-react";
import { toast } from "sonner";

import {
  ApiRequestError,
  downloadReviewDocumentSource,
  getReviewDocumentSourceDownloadUrl,
  getReviewDocumentSourceMeta,
  type ReviewDocumentSourceMeta,
  type ReviewDocumentSourceKind,
  userHeaders,
} from "@/lib/api";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { Input } from "@/components/ui/input";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";

const PdfPageViewer = dynamic(
  () =>
    import("@/components/review-detail/PdfPageViewer").then(
      (module) => module.PdfPageViewer,
    ),
  { ssr: false },
);

type DocumentSourcePreviewDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  runId: string;
  sourceKind: ReviewDocumentSourceKind | null;
  sourceId: string | null;
  initialPage?: number | null;
  docTitle?: string | null;
};

type PreviewState = "idle" | "loading" | "ready" | "not_found" | "unsupported" | "render_error";

function formatBytes(value?: number | null): string {
  if (!value || value <= 0) {
    return "-";
  }
  if (value < 1024) {
    return `${value} B`;
  }
  if (value < 1024 * 1024) {
    return `${(value / 1024).toFixed(1)} KB`;
  }
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

export function DocumentSourcePreviewDialog({
  open,
  onOpenChange,
  runId,
  sourceKind,
  sourceId,
  initialPage,
  docTitle,
}: DocumentSourcePreviewDialogProps) {
  const [meta, setMeta] = useState<ReviewDocumentSourceMeta | null>(null);
  const [state, setState] = useState<PreviewState>("idle");
  const [errorText, setErrorText] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [pageNumber, setPageNumber] = useState(Math.max(1, initialPage ?? 1));
  const [pageInput, setPageInput] = useState(String(Math.max(1, initialPage ?? 1)));
  const [numPages, setNumPages] = useState<number | null>(null);
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const [pageWidth, setPageWidth] = useState<number>(720);
  const preferredPage = Math.max(1, initialPage ?? 1);
  const isTableCell = sourceKind === "table_cell";

  const downloadUrl = useMemo(() => {
    if (!sourceKind || !sourceId) return "";
    return getReviewDocumentSourceDownloadUrl(runId, sourceKind, sourceId);
  }, [runId, sourceKind, sourceId]);
  const documentHeaders = useMemo(() => userHeaders(), []);

  useEffect(() => {
    setPageNumber(Math.max(1, initialPage ?? 1));
    setPageInput(String(Math.max(1, initialPage ?? 1)));
  }, [initialPage, sourceId, sourceKind]);

  useEffect(() => {
    setPageInput(String(pageNumber));
  }, [pageNumber]);

  useEffect(() => {
    if (!open || !sourceKind || !sourceId) {
      setMeta(null);
      setState("idle");
      setErrorText(null);
      setNumPages(null);
      return;
    }

    let cancelled = false;
    setState("loading");
    setErrorText(null);
    setNumPages(null);

    void getReviewDocumentSourceMeta(runId, sourceKind, sourceId, preferredPage)
      .then((result) => {
        if (cancelled) return;
        setMeta(result);
        setState(result.preview_supported === "pdf" || result.preview_supported === "table_cell" ? "ready" : "unsupported");
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setMeta(null);
        if (error instanceof ApiRequestError && error.status === 404) {
          setState("not_found");
          setErrorText("原文已不可用");
          return;
        }
        setState("render_error");
        setErrorText(error instanceof Error ? error.message : "加载原文失败");
      });

    return () => {
      cancelled = true;
    };
  }, [open, preferredPage, runId, sourceKind, sourceId]);

  useEffect(() => {
    if (!open || !viewportRef.current) return;
    const element = viewportRef.current;
    const updateWidth = () => {
      const nextWidth = Math.max(280, Math.floor(element.clientWidth - 24));
      setPageWidth(nextWidth);
    };
    updateWidth();
    const observer = new ResizeObserver(() => updateWidth());
    observer.observe(element);
    return () => observer.disconnect();
  }, [open, state]);

  async function handleDownload() {
    if (!sourceKind || !sourceId || sourceKind === "table_cell") return;
    setDownloading(true);
    try {
      await downloadReviewDocumentSource(runId, sourceKind, sourceId, pageNumber);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "下载失败");
    } finally {
      setDownloading(false);
    }
  }

  function handlePdfLoadSuccess(nextNumPages: number | null) {
    setNumPages(nextNumPages);
    setState("ready");
    setErrorText(null);
    if (nextNumPages) {
      setPageNumber((currentPage) => Math.min(Math.max(currentPage, 1), nextNumPages));
    }
  }

  function handlePdfLoadError(error: Error) {
    setState("render_error");
    setErrorText(error.message || "该原文无法正常显示");
  }

  function handleJumpToPage() {
    const raw = Number.parseInt(pageInput, 10);
    if (Number.isNaN(raw) || raw < 1) {
      toast.error("请输入有效页码");
      setPageInput(String(pageNumber));
      return;
    }
    const target = numPages ? Math.min(raw, numPages) : raw;
    setPageNumber(target);
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="document-source-preview-dialog"
        className="!flex h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] !max-w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden p-0 sm:h-[min(820px,88vh)] sm:w-[96vw] sm:!max-w-[1100px]"
      >
        <div className="flex min-h-0 flex-1 flex-col">
          <DialogHeader className="shrink-0 border-b border-border-faint px-6 py-4">
            <DialogTitle className="flex items-center gap-2">
              <FileText className="size-4 text-muted-foreground" />
              <span className="truncate">{meta?.original_name || docTitle || "原文预览"}</span>
            </DialogTitle>
            <DialogDescription>
              {sourceKind === "table_cell" ? "表格单元格预览" : sourceKind === "case" ? "病例原文预览" : "知识文档原文预览"}
            </DialogDescription>
          </DialogHeader>

          <div className="flex shrink-0 flex-col gap-3 border-b border-border-faint px-6 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={sourceKind === "kb" ? "info" : "success"}>
                {sourceKind === "table_cell" ? "表格单元格" : sourceKind === "case" ? "病例原文" : "知识文档原文"}
              </Badge>
              {meta?.content_type ? <Badge variant="outline">{meta.content_type}</Badge> : null}
              {meta?.content_length != null ? (
                <Badge variant="outline">{formatBytes(meta.content_length)}</Badge>
              ) : null}
              <span className="text-xs text-muted-foreground">
                {meta ? `${meta.preview_supported === "pdf" ? "PDF 在线预览" : meta.preview_supported === "table_cell" ? "单元格在线预览" : "仅支持下载查看"}` : "正在加载元信息"}
              </span>
              {!initialPage && (sourceKind === "case" || sourceKind === "kb") ? (
                <span className="text-xs text-muted-foreground">缺少稳定页码，默认从第 1 页开始。</span>
              ) : null}
            </div>
            <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
              {state === "ready" && meta?.preview_supported === "pdf" ? (
                <div className="flex flex-1 flex-wrap items-center gap-2">
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setPageNumber((value) => Math.max(1, value - 1))}
                    disabled={pageNumber <= 1}
                  >
                    上一页
                  </Button>
                  <span className="min-w-[88px] text-center text-xs text-muted-foreground">
                    第 {pageNumber} 页{numPages ? ` / ${numPages}` : ""}
                  </span>
                  <Button
                    type="button"
                    variant="outline"
                    size="sm"
                    onClick={() => setPageNumber((value) => Math.min(numPages ?? value + 1, value + 1))}
                    disabled={numPages !== null && pageNumber >= numPages}
                  >
                    下一页
                  </Button>
                  <div className="flex items-center gap-2">
                    <Input
                      data-testid="document-source-page-input"
                      inputMode="numeric"
                      pattern="[0-9]*"
                      value={pageInput}
                      onChange={(event) => setPageInput(event.target.value)}
                      onKeyDown={(event) => {
                        if (event.key === "Enter") {
                          event.preventDefault();
                          handleJumpToPage();
                        }
                      }}
                      className="h-9 w-20"
                      aria-label="跳转页码"
                    />
                    <Button data-testid="document-source-jump-button" type="button" variant="outline" size="sm" onClick={handleJumpToPage}>
                      <CornerDownRight className="mr-2 size-4" />
                      跳转
                    </Button>
                  </div>
                  {preferredPage > 1 ? (
                    <Button
                      type="button"
                      variant="ghost"
                      size="sm"
                      onClick={() => setPageNumber(Math.min(preferredPage, numPages ?? preferredPage))}
                    >
                      回到定位页
                    </Button>
                  ) : null}
                </div>
              ) : null}
              {!isTableCell ? (
                <Button data-testid="document-source-download-button" type="button" variant="outline" size="sm" onClick={() => void handleDownload()} disabled={downloading}>
                  {downloading ? <Loader2 className="mr-2 size-4 animate-spin" /> : <Download className="mr-2 size-4" />}
                  下载原文件
                </Button>
              ) : null}
            </div>
          </div>

          <div ref={viewportRef} className="min-h-0 flex-1 overflow-hidden px-6 py-4">
            {state === "loading" || state === "idle" ? (
              <div className="h-full space-y-4">
                <Skeleton className="h-5 w-48" />
                <Skeleton className="h-[calc(100%-2.25rem)] min-h-[360px] w-full rounded-lg" />
              </div>
            ) : null}

            {state === "not_found" ? (
              <Alert variant="destructive">
                <AlertCircle className="size-4" />
                <AlertTitle>原文已不可用</AlertTitle>
                <AlertDescription>{errorText || "文件不存在或已被移除。"}</AlertDescription>
              </Alert>
            ) : null}

            {state === "unsupported" ? (
              <Alert>
                <AlertCircle className="size-4" />
                <AlertTitle>该文件类型暂不支持在线预览</AlertTitle>
                <AlertDescription className="space-y-3">
                  <div>请使用“下载原文件”查看完整内容。</div>
                  {!isTableCell ? (
                    <Button type="button" variant="outline" size="sm" onClick={() => void handleDownload()} disabled={downloading}>
                      {downloading ? <Loader2 className="mr-2 size-4 animate-spin" /> : <Download className="mr-2 size-4" />}
                      下载原文件
                    </Button>
                  ) : null}
                </AlertDescription>
              </Alert>
            ) : null}

            {state === "ready" && meta?.preview_supported === "table_cell" ? (
              <ScrollArea className="h-full rounded-lg border border-border-faint bg-secondary/30">
                <div className="space-y-4 p-4">
                  <div className="grid gap-3 text-sm sm:grid-cols-2 lg:grid-cols-4">
                    <div className="rounded-md border border-border-faint bg-background px-3 py-2">
                      <div className="text-xs text-muted-foreground">Sheet</div>
                      <div className="mt-1 font-medium">{meta.cell?.sheet_name || "-"}</div>
                    </div>
                    <div className="rounded-md border border-border-faint bg-background px-3 py-2">
                      <div className="text-xs text-muted-foreground">Cell</div>
                      <div className="mt-1 font-medium">{meta.cell?.cell_coord || "-"}</div>
                    </div>
                    <div className="rounded-md border border-border-faint bg-background px-3 py-2">
                      <div className="text-xs text-muted-foreground">Column</div>
                      <div className="mt-1 font-medium">{meta.cell?.col_name || meta.cell?.col_letter || "-"}</div>
                    </div>
                    <div className="rounded-md border border-border-faint bg-background px-3 py-2">
                      <div className="text-xs text-muted-foreground">Value</div>
                      <div className="mt-1 break-words font-medium">{meta.cell?.raw_value || "-"}</div>
                    </div>
                  </div>
                  <div className="overflow-auto rounded-md border border-border-faint bg-background">
                    <table className="min-w-full border-collapse text-xs">
                      <tbody>
                        {(meta.preview_window?.rows || []).map((row) => (
                          <tr key={String(row.row_idx ?? "")}>
                            <th className="sticky left-0 border-r border-border-faint bg-secondary px-2 py-1 text-right font-medium text-muted-foreground">
                              {row.row_idx ?? ""}
                            </th>
                            {(row.cells || []).map((cell) => (
                              <td
                                key={String(cell.coord ?? "")}
                                className={`max-w-[220px] border-r border-t border-border-faint px-2 py-1 align-top ${cell.is_target ? "bg-warning-bg font-semibold text-foreground" : "text-muted-foreground"}`}
                              >
                                <div className="text-[10px] text-muted-foreground">{cell.coord}</div>
                                <div className="break-words">{cell.value || ""}</div>
                              </td>
                            ))}
                          </tr>
                        ))}
                      </tbody>
                    </table>
                  </div>
                </div>
              </ScrollArea>
            ) : null}

            {state === "render_error" ? (
              <Alert variant="destructive">
                <AlertCircle className="size-4" />
                <AlertTitle>该原文无法正常显示</AlertTitle>
                <AlertDescription className="space-y-3">
                  <div>{errorText || "请尝试下载原文件后查看。"}</div>
                  {!isTableCell ? (
                    <Button type="button" variant="outline" size="sm" onClick={() => void handleDownload()} disabled={downloading}>
                      {downloading ? <Loader2 className="mr-2 size-4 animate-spin" /> : <Download className="mr-2 size-4" />}
                      下载原文件
                    </Button>
                  ) : null}
                </AlertDescription>
              </Alert>
            ) : null}

            {state === "ready" && meta?.preview_supported === "pdf" ? (
              <ScrollArea className="h-full rounded-lg border border-border-faint bg-secondary/30">
                <div className="flex justify-center px-3 py-4">
                  <PdfPageViewer
                    key={`${sourceKind ?? "source"}-${sourceId ?? "id"}-${meta?.etag ?? "preview"}`}
                    url={downloadUrl}
                    headers={documentHeaders}
                    pageNumber={pageNumber}
                    pageWidth={pageWidth}
                    title={meta?.original_name || docTitle || "PDF 原文预览"}
                    onDocumentLoadSuccess={handlePdfLoadSuccess}
                    onDocumentLoadError={handlePdfLoadError}
                  />
                </div>
              </ScrollArea>
            ) : null}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

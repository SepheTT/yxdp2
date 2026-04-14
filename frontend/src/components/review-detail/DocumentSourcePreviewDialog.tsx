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
  sourceKind: "kb" | "case" | null;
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
  const [pdfObjectUrl, setPdfObjectUrl] = useState<string | null>(null);
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const [pageWidth, setPageWidth] = useState<number>(720);
  const preferredPage = Math.max(1, initialPage ?? 1);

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
      setPdfObjectUrl((current) => {
        if (current) {
          URL.revokeObjectURL(current);
        }
        return null;
      });
      return;
    }

    let cancelled = false;
    setState("loading");
    setErrorText(null);
    setNumPages(null);

    void getReviewDocumentSourceMeta(runId, sourceKind, sourceId)
      .then((result) => {
        if (cancelled) return;
        setMeta(result);
        setState(result.preview_supported === "pdf" ? "ready" : "unsupported");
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
  }, [open, runId, sourceKind, sourceId]);

  useEffect(() => {
    if (!(open && state === "ready" && meta?.preview_supported === "pdf" && sourceKind && sourceId)) {
      return;
    }

    let cancelled = false;

    setPdfObjectUrl((current) => {
      if (current) {
        URL.revokeObjectURL(current);
      }
      return null;
    });

    void fetch(downloadUrl, { headers: userHeaders() })
      .then(async (response) => {
        if (!response.ok) {
          if (response.status === 404) {
            throw new ApiRequestError(404, "原文已不可用");
          }
          throw new ApiRequestError(response.status, "加载原文失败");
        }
        const blob = await response.blob();
        if (cancelled) {
          return;
        }
        const nextUrl = URL.createObjectURL(blob);
        setPdfObjectUrl(nextUrl);
      })
      .catch((error: unknown) => {
        if (cancelled) {
          return;
        }
        setPdfObjectUrl(null);
        if (error instanceof ApiRequestError && error.status === 404) {
          setState("not_found");
          setErrorText("原文已不可用");
          return;
        }
        setState("render_error");
        setErrorText(error instanceof Error ? error.message : "该原文无法正常显示");
      });

    return () => {
      cancelled = true;
    };
  }, [downloadUrl, meta?.preview_supported, open, runId, sourceId, sourceKind, state]);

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
    if (!sourceKind || !sourceId) return;
    setDownloading(true);
    try {
      await downloadReviewDocumentSource(runId, sourceKind, sourceId);
    } catch (error) {
      toast.error(error instanceof Error ? error.message : "下载失败");
    } finally {
      setDownloading(false);
    }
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
      <DialogContent data-testid="document-source-preview-dialog" className="max-w-[min(96vw,1100px)] p-0">
        <div className="flex max-h-[88vh] flex-col">
          <DialogHeader className="border-b border-border-faint px-6 py-4">
            <DialogTitle className="flex items-center gap-2">
              <FileText className="size-4 text-muted-foreground" />
              <span className="truncate">{meta?.original_name || docTitle || "原文预览"}</span>
            </DialogTitle>
            <DialogDescription>
              {sourceKind === "case" ? "病例原文预览" : "知识文档原文预览"}
            </DialogDescription>
          </DialogHeader>

          <div className="flex flex-col gap-3 border-b border-border-faint px-6 py-3">
            <div className="flex flex-wrap items-center gap-2">
              <Badge variant={sourceKind === "case" ? "success" : "info"}>
                {sourceKind === "case" ? "病例原文" : "知识文档原文"}
              </Badge>
              {meta?.content_type ? <Badge variant="outline">{meta.content_type}</Badge> : null}
              {meta?.content_length != null ? (
                <Badge variant="outline">{formatBytes(meta.content_length)}</Badge>
              ) : null}
              <span className="text-xs text-muted-foreground">
                {meta ? `${meta.preview_supported === "pdf" ? "PDF 在线预览" : "仅支持下载查看"}` : "正在加载元信息"}
              </span>
              {sourceKind === "case" && !initialPage ? (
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
              <Button data-testid="document-source-download-button" type="button" variant="outline" size="sm" onClick={() => void handleDownload()} disabled={downloading}>
                {downloading ? <Loader2 className="mr-2 size-4 animate-spin" /> : <Download className="mr-2 size-4" />}
                下载原文件
              </Button>
            </div>
          </div>

          <div ref={viewportRef} className="flex-1 px-6 py-4">
            {state === "loading" || state === "idle" ? (
              <div className="space-y-4">
                <Skeleton className="h-5 w-48" />
                <Skeleton className="h-[520px] w-full rounded-lg" />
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
                  <Button type="button" variant="outline" size="sm" onClick={() => void handleDownload()} disabled={downloading}>
                    {downloading ? <Loader2 className="mr-2 size-4 animate-spin" /> : <Download className="mr-2 size-4" />}
                    下载原文件
                  </Button>
                </AlertDescription>
              </Alert>
            ) : null}

            {state === "render_error" ? (
              <Alert variant="destructive">
                <AlertCircle className="size-4" />
                <AlertTitle>该原文无法正常显示</AlertTitle>
                <AlertDescription className="space-y-3">
                  <div>{errorText || "请尝试下载原文件后查看。"}</div>
                  <Button type="button" variant="outline" size="sm" onClick={() => void handleDownload()} disabled={downloading}>
                    {downloading ? <Loader2 className="mr-2 size-4 animate-spin" /> : <Download className="mr-2 size-4" />}
                    下载原文件
                  </Button>
                </AlertDescription>
              </Alert>
            ) : null}

            {state === "ready" && meta?.preview_supported === "pdf" ? (
              <ScrollArea className="h-[calc(88vh-180px)] rounded-lg border border-border-faint bg-secondary/30">
                <div className="flex justify-center px-3 py-4">
                  {pdfObjectUrl ? (
                    <PdfPageViewer
                      objectUrl={pdfObjectUrl}
                      pageNumber={pageNumber}
                      title={meta?.original_name || docTitle || "PDF 原文预览"}
                    />
                  ) : (
                    <Skeleton className="h-[520px] w-full rounded-lg" />
                  )}
                </div>
              </ScrollArea>
            ) : null}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

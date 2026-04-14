"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { Document, Page, pdfjs } from "react-pdf";
import { AlertCircle, Download, FileText, Loader2 } from "lucide-react";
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
import { Button } from "@/components/ui/button";
import {
  Dialog,
  DialogContent,
  DialogDescription,
  DialogHeader,
  DialogTitle,
} from "@/components/ui/dialog";
import { ScrollArea } from "@/components/ui/scroll-area";
import { Skeleton } from "@/components/ui/skeleton";

pdfjs.GlobalWorkerOptions.workerSrc = "/pdfjs/pdf.worker.min.mjs";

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
  const [numPages, setNumPages] = useState<number | null>(null);
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const [pageWidth, setPageWidth] = useState<number>(720);

  const downloadUrl = useMemo(() => {
    if (!sourceKind || !sourceId) return "";
    return getReviewDocumentSourceDownloadUrl(runId, sourceKind, sourceId);
  }, [runId, sourceKind, sourceId]);
  const documentOptions = useMemo(() => ({ httpHeaders: userHeaders() }), []);

  useEffect(() => {
    setPageNumber(Math.max(1, initialPage ?? 1));
  }, [initialPage, sourceId, sourceKind]);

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

  function handleDocumentLoadSuccess({ numPages: loadedPages }: { numPages: number }) {
    setNumPages(loadedPages);
    setPageNumber((current) => Math.min(Math.max(current, 1), loadedPages));
  }

  function handleDocumentLoadError() {
    setState("render_error");
    setErrorText("该原文无法正常显示");
  }

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent className="max-w-[min(96vw,1100px)] p-0">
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

          <div className="flex items-center justify-between gap-3 border-b border-border-faint px-6 py-3">
            <div className="text-xs text-muted-foreground">
              {meta ? `${meta.preview_supported === "pdf" ? "PDF 在线预览" : "仅支持下载查看"}` : "正在加载元信息"}
            </div>
            <div className="flex items-center gap-2">
              {state === "ready" && meta?.preview_supported === "pdf" ? (
                <>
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
                </>
              ) : null}
              <Button type="button" variant="outline" size="sm" onClick={() => void handleDownload()} disabled={downloading}>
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
                <AlertDescription>请使用“下载原文件”查看完整内容。</AlertDescription>
              </Alert>
            ) : null}

            {state === "render_error" ? (
              <Alert variant="destructive">
                <AlertCircle className="size-4" />
                <AlertTitle>该原文无法正常显示</AlertTitle>
                <AlertDescription>{errorText || "请尝试下载原文件后查看。"}</AlertDescription>
              </Alert>
            ) : null}

            {state === "ready" && meta?.preview_supported === "pdf" ? (
              <ScrollArea className="h-[calc(88vh-180px)] rounded-lg border border-border-faint bg-secondary/30">
                <div className="flex justify-center px-3 py-4">
                  <Document
                    file={downloadUrl}
                    options={documentOptions}
                    loading={<Skeleton className="h-[520px] w-full rounded-lg" />}
                    onLoadSuccess={handleDocumentLoadSuccess}
                    onLoadError={handleDocumentLoadError}
                    error=""
                  >
                    <Page
                      key={`${sourceKind}-${sourceId}-${pageNumber}`}
                      pageNumber={pageNumber}
                      width={pageWidth}
                      renderAnnotationLayer={false}
                      renderTextLayer={false}
                    />
                  </Document>
                </div>
              </ScrollArea>
            ) : null}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

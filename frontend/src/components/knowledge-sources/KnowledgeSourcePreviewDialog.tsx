"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { AlertCircle, CornerDownRight, Download, FileText, Loader2 } from "lucide-react";
import { toast } from "sonner";

import { userHeaders, type KnowledgeSourceMeta } from "@/lib/api";
import {
  downloadKnowledgeSource,
  fetchKnowledgeSourceMeta,
  knowledgeSourceDownloadUrl,
  knowledgeSourceErrorText,
  type KnowledgeSourceOwner,
} from "@/lib/knowledge-source-preview";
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

type KnowledgeSourcePreviewDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  owner: KnowledgeSourceOwner | null;
  sourceRef: string | null;
  initialPage?: number | null;
  docTitle?: string | null;
};

type PreviewState = "idle" | "loading" | "ready" | "download_only" | "not_found" | "render_error";

/** A stable primitive key for the effect deps — `owner` is a fresh object per render. */
function ownerKey(owner: KnowledgeSourceOwner | null): string {
  if (!owner) return "";
  if (owner.runtime === "chat") return `chat:${owner.sessionId}:${owner.messageId}`;
  if (owner.runtime === "skill_run") return `skill_run:${owner.runId}`;
  return `general_run:${owner.runId}`;
}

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

export function KnowledgeSourcePreviewDialog({
  open,
  onOpenChange,
  owner,
  sourceRef,
  initialPage,
  docTitle,
}: KnowledgeSourcePreviewDialogProps) {
  const [meta, setMeta] = useState<KnowledgeSourceMeta | null>(null);
  const [state, setState] = useState<PreviewState>("idle");
  const [errorText, setErrorText] = useState<string | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [pageNumber, setPageNumber] = useState(Math.max(1, initialPage ?? 1));
  const [pageInput, setPageInput] = useState(String(Math.max(1, initialPage ?? 1)));
  const [numPages, setNumPages] = useState<number | null>(null);
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const [pageWidth, setPageWidth] = useState<number>(720);
  const preferredPage = Math.max(1, initialPage ?? 1);

  const ownerRef = ownerKey(owner);
  const downloadUrl = useMemo(() => {
    if (!owner || !sourceRef) return "";
    return knowledgeSourceDownloadUrl(owner, sourceRef);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ownerRef, sourceRef]);
  const documentHeaders = useMemo(() => userHeaders(), []);

  useEffect(() => {
    setPageNumber(Math.max(1, initialPage ?? 1));
    setPageInput(String(Math.max(1, initialPage ?? 1)));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialPage, ownerRef, sourceRef]);

  useEffect(() => {
    setPageInput(String(pageNumber));
  }, [pageNumber]);

  useEffect(() => {
    if (!open || !owner || !sourceRef) {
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

    void fetchKnowledgeSourceMeta(owner, sourceRef)
      .then((result) => {
        if (cancelled) return;
        setMeta(result);
        setState(result.preview_supported === "pdf" ? "ready" : "download_only");
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setMeta(null);
        const mapped = knowledgeSourceErrorText(error);
        setState(mapped.unavailable ? "not_found" : "render_error");
        setErrorText(mapped.text);
      });

    return () => {
      cancelled = true;
    };
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [open, ownerRef, sourceRef]);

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
    if (!owner || !sourceRef) return;
    setDownloading(true);
    try {
      await downloadKnowledgeSource(owner, sourceRef);
    } catch (error) {
      const mapped = knowledgeSourceErrorText(error);
      toast.error(mapped.text);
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

  const title = meta?.original_name || docTitle || "原文预览";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="knowledge-source-preview-dialog"
        className="!flex h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] !max-w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden p-0 sm:h-[min(820px,88vh)] sm:w-[96vw] sm:!max-w-[1100px]"
      >
        <div className="flex min-h-0 flex-1 flex-col">
          <DialogHeader className="shrink-0 border-b border-faint px-6 py-4">
            <DialogTitle className="flex items-center gap-2">
              <FileText className="size-4 text-muted-foreground" />
              <span className="truncate">{title}</span>
            </DialogTitle>
            <DialogDescription>知识来源原文预览</DialogDescription>
          </DialogHeader>

          <div className="flex shrink-0 flex-col gap-3 border-b border-faint px-6 py-3">
            <div className="flex flex-wrap items-center gap-2">
              {meta?.content_type ? <Badge variant="outline">{meta.content_type}</Badge> : null}
              {meta?.content_length != null ? (
                <Badge variant="outline">{formatBytes(meta.content_length)}</Badge>
              ) : null}
              <span className="text-xs text-muted-foreground">
                {meta ? (meta.preview_supported === "pdf" ? "PDF 在线预览" : "仅支持下载查看") : "正在加载元信息"}
              </span>
            </div>
            <div className="flex flex-col gap-2 sm:flex-row sm:flex-wrap sm:items-center sm:justify-between">
              {state === "ready" ? (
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
                      data-testid="knowledge-source-page-input"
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
                    <Button data-testid="knowledge-source-jump-button" type="button" variant="outline" size="sm" onClick={handleJumpToPage}>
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
              {state !== "not_found" ? (
                <Button
                  data-testid="knowledge-source-download-button"
                  type="button"
                  variant="outline"
                  size="sm"
                  onClick={() => void handleDownload()}
                  disabled={downloading}
                >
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
                <AlertTitle>{errorText}</AlertTitle>
              </Alert>
            ) : null}

            {state === "download_only" ? (
              <Alert>
                <AlertCircle className="size-4" />
                <AlertTitle>该文件类型暂不支持在线预览</AlertTitle>
                <AlertDescription className="space-y-3">
                  <div>请使用"下载原文件"查看完整内容。</div>
                </AlertDescription>
              </Alert>
            ) : null}

            {state === "render_error" ? (
              <Alert variant="destructive">
                <AlertCircle className="size-4" />
                <AlertTitle>该原文无法正常显示</AlertTitle>
                <AlertDescription>{errorText || "请尝试下载原文件后查看。"}</AlertDescription>
              </Alert>
            ) : null}

            {state === "ready" ? (
              <ScrollArea className="h-full rounded-lg border border-faint bg-secondary/30">
                <div className="flex justify-center px-3 py-4">
                  <PdfPageViewer
                    key={`${ownerRef}-${sourceRef ?? "ref"}-${meta?.etag ?? "preview"}`}
                    url={downloadUrl}
                    headers={documentHeaders}
                    pageNumber={pageNumber}
                    pageWidth={pageWidth}
                    title={title}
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

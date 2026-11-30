"use client";

import React from "react";
import { Suspense, lazy, type RefObject, useEffect, useMemo, useRef, useState } from "react";
import { AlertCircle, Download, FileImage, FileText, Loader2 } from "lucide-react";
import { toast } from "sonner";

import {
  ApiRequestError,
  downloadLibraryFile,
  fetchLibraryFileBlob,
  getLibraryFileTextPreview,
  type LibraryFile,
  type LibraryFileTextPreview,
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
import { Skeleton } from "@/components/ui/skeleton";
import { MarkdownRenderer } from "@/components/chat/MarkdownRenderer";
import { cn } from "@/lib/utils";

const MARKDOWN_EXTENSIONS = new Set([".md", ".markdown"]);

const PdfPageViewer = lazy(
  () =>
    import("@/components/review-detail/PdfPageViewer").then((module) => ({
      default: module.PdfPageViewer,
    })),
);

type PreviewKind = "pdf" | "image" | "text" | "unsupported";
type PreviewState = "idle" | "loading" | "ready" | "unsupported" | "error";

type LibraryFilePreviewDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  file: LibraryFile | null;
  initialPage?: number;
  libraryMode?: boolean;
  sidebar?: (onJump: (page: number) => void) => React.ReactNode;
  returnFocusTo?: RefObject<HTMLElement>;
  referenceSource?: boolean;
};

type LibraryFilePreviewBodyProps = {
  /** Loads and shows the file only while active (dialog open / drawer open). */
  active: boolean;
  file: LibraryFile | null;
  initialPage?: number;
  /** Bump to jump to `initialPage` again even when the page number is unchanged. */
  jumpKey?: number;
  className?: string;
  /** Let the PDF frame fill the available height (identity drawer). */
  fillHeight?: boolean;
  libraryMode?: boolean;
  referenceSource?: boolean;
};

const IMAGE_EXTENSIONS = new Set([
  ".png", ".jpg", ".jpeg", ".gif", ".webp", ".bmp", ".svg",
]);
const TEXT_EXTENSIONS = new Set([
  ".txt", ".md", ".markdown", ".csv", ".tsv", ".json", ".jsonl",
  ".yaml", ".yml", ".xml", ".log", ".ini", ".cfg", ".conf",
  ".py", ".js", ".jsx", ".ts", ".tsx", ".css", ".scss", ".html",
  ".htm", ".sql", ".sh", ".bash", ".zsh",
]);

function inferPreviewKind(filename: string): PreviewKind {
  const lowered = filename.toLowerCase();
  if (lowered.endsWith(".pdf")) return "pdf";
  const dot = lowered.lastIndexOf(".");
  const ext = dot >= 0 ? lowered.slice(dot) : "";
  if (IMAGE_EXTENSIONS.has(ext)) return "image";
  if (TEXT_EXTENSIONS.has(ext)) return "text";
  return "unsupported";
}

function formatBytes(value?: number | null): string {
  if (!value || value <= 0) return "-";
  if (value < 1024) return `${value} B`;
  if (value < 1024 * 1024) return `${(value / 1024).toFixed(1)} KB`;
  return `${(value / (1024 * 1024)).toFixed(1)} MB`;
}

function getPreviewErrorMessage(error: unknown, fallback: string): string {
  if (
    error instanceof ApiRequestError &&
    error.status === 404 &&
    (error.detail === "FILE_MISSING" || error.message === "FILE_MISSING")
  ) {
    return "原文件已找不到，暂时无法预览。";
  }
  return error instanceof ApiRequestError && error.status === 403 ? "你没有权限查看这份原文件。" : fallback;
}

/**
 * The preview itself (toolbar + viewport), embeddable outside the dialog — the
 * identity drawer shows it beside the fields so a cited page opens in place.
 */
export function LibraryFilePreviewBody({
  active: open,
  file,
  initialPage,
  jumpKey = 0,
  className,
  fillHeight = false,
  libraryMode = false,
  referenceSource = false,
}: LibraryFilePreviewBodyProps) {
  const [state, setState] = useState<PreviewState>("idle");
  const [errorText, setErrorText] = useState<string | null>(null);
  const [binaryUrl, setBinaryUrl] = useState<string | null>(null);
  const [textPreview, setTextPreview] = useState<LibraryFileTextPreview | null>(null);
  const [downloading, setDownloading] = useState(false);
  const [pageNumber, setPageNumber] = useState(1);
  const [pageInput, setPageInput] = useState("1");
  const [numPages, setNumPages] = useState<number | null>(null);
  const viewportRef = useRef<HTMLDivElement | null>(null);
  const [pageWidth, setPageWidth] = useState<number>(720);

  const previewKind = useMemo(
    () => (file ? inferPreviewKind(file.original_name) : "unsupported"),
    [file],
  );
  const isMarkdown = useMemo(() => {
    if (!file) return false;
    const lowered = file.original_name.toLowerCase();
    const dot = lowered.lastIndexOf(".");
    return dot >= 0 && MARKDOWN_EXTENSIONS.has(lowered.slice(dot));
  }, [file]);
  const sourceFileKnownUnavailable =
    file?.stored_file_exists === false || !!file?.stored_file_error;
  const sourceFileAvailable = !sourceFileKnownUnavailable;

  useEffect(() => {
    if (!binaryUrl) return;
    return () => URL.revokeObjectURL(binaryUrl);
  }, [binaryUrl]);

  useEffect(() => {
    if (!open) return;
    setPageNumber(initialPage ?? 1);
    setPageInput(String(initialPage ?? 1));
    setNumPages(null);
  }, [file?.file_id, initialPage, open, jumpKey]);

  useEffect(() => {
    setPageInput(String(pageNumber));
  }, [pageNumber]);

  useEffect(() => {
    if (!open || !file) {
      setState("idle");
      setErrorText(null);
      setBinaryUrl(null);
      setTextPreview(null);
      return;
    }

    let cancelled = false;
    setState(previewKind === "unsupported" ? "unsupported" : "loading");
    setErrorText(null);
    setBinaryUrl(null);
    setTextPreview(null);

    if (sourceFileKnownUnavailable) {
      setState("error");
      setErrorText(
        file?.stored_file_error === "FILE_PROBE_FAILED"
          ? "暂时无法确认原文件是否可用，请稍后重试。"
          : file?.stored_file_error
            ? "原文件的位置待核对，暂时无法预览。"
            : "原文件已找不到，暂时无法预览。",
      );
      return;
    }

    if (previewKind === "unsupported") {
      return;
    }

    if (previewKind === "text") {
      void getLibraryFileTextPreview(file.file_id, { referenceSource })
        .then((result) => {
          if (cancelled) return;
          setTextPreview(result);
          setState("ready");
        })
        .catch((error: unknown) => {
          if (cancelled) return;
          if (error instanceof ApiRequestError && error.status === 415) {
            setState("unsupported");
            return;
          }
          setState("error");
          setErrorText(getPreviewErrorMessage(error, "加载文本预览失败"));
        });
      return () => {
        cancelled = true;
      };
    }

    void fetchLibraryFileBlob(file.file_id, { inline: true, referenceSource })
      .then((blob) => {
        if (cancelled) return;
        setBinaryUrl(URL.createObjectURL(blob));
        setState("ready");
      })
      .catch((error: unknown) => {
        if (cancelled) return;
        setState("error");
        setErrorText(getPreviewErrorMessage(error, "加载文件预览失败"));
      });

    return () => {
      cancelled = true;
    };
  }, [file, open, previewKind, referenceSource, sourceFileKnownUnavailable]);

  useEffect(() => {
    if (!open || previewKind !== "pdf" || !viewportRef.current) return;
    const element = viewportRef.current;
    const updateWidth = () => {
      const nextWidth = Math.max(280, Math.floor(element.clientWidth - 24));
      setPageWidth(nextWidth);
    };
    updateWidth();
    const observer = new ResizeObserver(() => updateWidth());
    observer.observe(element);
    return () => observer.disconnect();
  }, [open, previewKind, state]);

  async function handleDownload() {
    if (!file) return;
    setDownloading(true);
    try {
      await downloadLibraryFile(file.file_id, file.original_name, { referenceSource });
    } catch (error) {
      toast.error(getPreviewErrorMessage(error, "下载失败"));
    } finally {
      setDownloading(false);
    }
  }

  function handlePdfLoadSuccess(nextNumPages: number | null) {
    setNumPages(nextNumPages);
    if (nextNumPages) {
      setPageNumber((current) => Math.min(Math.max(current, 1), nextNumPages));
    }
    setState("ready");
    setErrorText(null);
  }

  function handlePdfLoadError() {
    setState("error");
    setErrorText("原文件无法预览，可以下载后查看。");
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

  const title = file?.original_name || "文件预览";

  return (
    <div
      className={cn("flex min-h-0 flex-1 flex-col", className)}
      data-page-number={pageNumber}
      data-page-input={pageInput}
    >
      <div className={cn("flex shrink-0 flex-wrap items-center gap-3 border-b border-faint px-6", libraryMode ? "justify-end py-1.5" : "justify-between py-3")}>
        {!libraryMode && <div className="flex flex-wrap items-center gap-2">
          <Badge variant="outline">{previewKind === "unsupported" ? "下载查看" : "在线预览"}</Badge>
          <Badge variant="outline">{formatBytes(file?.file_size_bytes)}</Badge>
          {textPreview?.content_type ? (
            <Badge variant="outline">{textPreview.content_type}</Badge>
          ) : null}
          {previewKind === "pdf" ? <Badge variant="outline">PDF</Badge> : null}
          {previewKind === "image" ? <Badge variant="outline">图片</Badge> : null}
          {previewKind === "text" ? <Badge variant="outline">文本</Badge> : null}
        </div>}
        <div className="flex flex-wrap items-center gap-2">
          {!libraryMode && state === "ready" && previewKind === "pdf" ? (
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
              <div className="flex items-center gap-2">
                <Input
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
                <Button type="button" variant="outline" size="sm" onClick={handleJumpToPage}>
                  跳转
                </Button>
              </div>
            </>
          ) : null}
          <Button
            type="button"
            variant="outline"
            size="sm"
            onClick={() => void handleDownload()}
            disabled={downloading || !sourceFileAvailable}
          >
            {downloading ? (
              <Loader2 className="mr-2 size-4 animate-spin" />
            ) : (
              <Download className="mr-2 size-4" />
            )}
            下载原文件
          </Button>
        </div>
      </div>

      <div ref={viewportRef} className={cn("min-h-0 flex-1 overflow-hidden", libraryMode ? "px-3 py-2" : "px-6 py-4")}>
        {state === "loading" || state === "idle" ? (
          <div className="h-full space-y-4">
            <Skeleton className="h-5 w-48" />
            <Skeleton className="h-[calc(100%-2.25rem)] min-h-[360px] w-full rounded-xl" />
          </div>
        ) : null}

        {state === "ready" && previewKind === "pdf" && binaryUrl ? (
          <div className="h-full overflow-auto rounded-lg border border-faint bg-secondary/30">
            <div
              className={
                fillHeight
                  ? "flex h-full justify-center px-3 py-4"
                  : "flex justify-center px-3 py-4"
              }
            >
              <Suspense
                fallback={
                  <div className="flex h-full min-h-[360px] items-center justify-center text-sm text-muted-foreground">
                    正在加载 PDF 组件…
                  </div>
                }
              >
                <PdfPageViewer
                  key={libraryMode ? jumpKey : undefined}
                  url={binaryUrl}
                  headers={{}}
                  pageNumber={libraryMode ? initialPage ?? 1 : pageNumber}
                  pageWidth={pageWidth}
                  title={title}
                  onDocumentLoadSuccess={handlePdfLoadSuccess}
                  onDocumentLoadError={handlePdfLoadError}
                  fillHeight={fillHeight}
                />
              </Suspense>
            </div>
          </div>
        ) : null}

        {state === "ready" && previewKind === "image" && binaryUrl ? (
          <div className="flex h-full items-center justify-center overflow-auto rounded-lg bg-surface-raised p-4">
            <img
              src={binaryUrl}
              alt={title}
              className="max-h-full max-w-full rounded-md object-contain shadow-sm"
            />
          </div>
        ) : null}

        {state === "ready" && previewKind === "text" && textPreview ? (
          <div className="flex h-full min-h-0 flex-col overflow-hidden rounded-lg border border-faint bg-white">
            {textPreview.truncated ? (
              <div className="shrink-0 border-b border-faint bg-surface-raised px-4 py-2 text-xs text-muted-foreground">
                文本较长，当前仅显示前 200 KB。
              </div>
            ) : null}
            <div className="min-h-0 flex-1 overflow-auto p-4">
              {isMarkdown ? (
                <MarkdownRenderer
                  content={textPreview.content}
                  className="prose prose-sm max-w-none text-sm"
                />
              ) : (
                <pre className="whitespace-pre-wrap break-words font-mono text-xs leading-6 text-foreground">
                  {textPreview.content}
                </pre>
              )}
            </div>
          </div>
        ) : null}

        {state === "unsupported" ? (
          <Alert>
            <AlertCircle className="size-4" />
            <AlertTitle>当前文件类型暂不支持在线预览</AlertTitle>
            <AlertDescription>可以继续使用上方的“下载原文件”按钮查看该文件。</AlertDescription>
          </Alert>
        ) : null}

        {state === "error" ? (
          <Alert variant="destructive">
            <AlertCircle className="size-4" />
            <AlertTitle>预览加载失败</AlertTitle>
            <AlertDescription>{errorText || "请稍后重试，或直接下载原文件查看。"}</AlertDescription>
          </Alert>
        ) : null}
      </div>
    </div>
  );
}

export function LibraryFilePreviewDialog({
  open,
  onOpenChange,
  file,
  initialPage,
  libraryMode = false,
  sidebar,
  returnFocusTo,
  referenceSource,
}: LibraryFilePreviewDialogProps) {
  const [jump, setJump] = useState<{ page: number; count: number } | null>(null);
  useEffect(() => { setJump(null); }, [open, file?.file_id, initialPage]);
  const previewKind = file ? inferPreviewKind(file.original_name) : "unsupported";
  const title = file?.original_name || "文件预览";

  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="library-file-preview-dialog"
        onCloseAutoFocus={event => {
          const trigger = returnFocusTo?.current;
          if (!trigger?.isConnected) return;
          event.preventDefault();
          trigger.focus();
        }}
        className="!flex h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] !max-w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden p-0 sm:h-[min(820px,88vh)] sm:w-[96vw] sm:!max-w-[1200px]"
      >
        <div className="flex min-h-0 flex-1 flex-col">
          <DialogHeader className={cn("shrink-0 border-b border-faint px-6 pr-12", libraryMode ? "py-2.5" : "py-4")}>
            <DialogTitle className="flex items-center gap-2">
              {previewKind === "image" ? (
                <FileImage className="size-4 text-muted-foreground" />
              ) : (
                <FileText className="size-4 text-muted-foreground" />
              )}
              <span className="truncate">{title}</span>
            </DialogTitle>
            <DialogDescription className={libraryMode ? "sr-only" : undefined}>资料库文件预览</DialogDescription>
          </DialogHeader>
          <div className="flex min-h-0 flex-1">
            <LibraryFilePreviewBody
              active={open}
              file={file}
              referenceSource={referenceSource}
              initialPage={jump?.page ?? initialPage}
              jumpKey={jump?.count}
              libraryMode={libraryMode}
              fillHeight={libraryMode && previewKind === "pdf"}
              className="min-w-0 flex-1"
            />
            {open && previewKind === "pdf" && sidebar?.(page => setJump(current => ({ page, count: (current?.count ?? 0) + 1 })))}
          </div>
        </div>
      </DialogContent>
    </Dialog>
  );
}

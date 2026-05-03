"use client";

import { useEffect, useState } from "react";
import dynamic from "next/dynamic";
import { AlertCircle, BookText, Copy, FileText } from "lucide-react";
import { toast } from "sonner";

import {
  ApiRequestError,
  getReviewKbEvidenceChunkPreview,
  type ReviewKbEvidenceChunkPreview,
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
import { Skeleton } from "@/components/ui/skeleton";
import { Separator } from "@/components/ui/separator";

const DocumentSourcePreviewDialog = dynamic(
  () =>
    import("@/components/review-detail/DocumentSourcePreviewDialog").then(
      (module) => module.DocumentSourcePreviewDialog,
    ),
  { ssr: false },
);

type KbEvidenceChunkPreviewDialogProps = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  runId: string;
  evidenceId: string | null;
  docTitle?: string | null;
};

type PreviewState = "idle" | "loading" | "ready" | "not_found" | "error";

function previewMetaLine(preview: ReviewKbEvidenceChunkPreview | null): string {
  if (!preview) {
    return "正在加载证据片段";
  }

  const bits: string[] = [];
  if (preview.doc_version) {
    bits.push(`版本 ${preview.doc_version}`);
  }
  if (preview.page_no) {
    bits.push(`第 ${preview.page_no} 页`);
  }
  if (preview.paragraph_id) {
    bits.push(`段落 ${preview.paragraph_id}`);
  }

  return bits.length > 0 ? bits.join(" · ") : "已持久化的知识库命中片段";
}

export function KbEvidenceChunkPreviewDialog({
  open,
  onOpenChange,
  runId,
  evidenceId,
  docTitle,
}: KbEvidenceChunkPreviewDialogProps) {
  const [preview, setPreview] = useState<ReviewKbEvidenceChunkPreview | null>(null);
  const [state, setState] = useState<PreviewState>("idle");
  const [errorText, setErrorText] = useState<string | null>(null);
  const [sourceDialogOpen, setSourceDialogOpen] = useState(false);

  useEffect(() => {
    if (!open) {
      setSourceDialogOpen(false);
    }
  }, [open]);

  useEffect(() => {
    if (!open || !evidenceId) {
      setPreview(null);
      setState("idle");
      setErrorText(null);
      return;
    }

    let cancelled = false;
    setState("loading");
    setErrorText(null);
    setPreview(null);

    void getReviewKbEvidenceChunkPreview(runId, evidenceId)
      .then((result) => {
        if (cancelled) {
          return;
        }
        setPreview(result);
        setState("ready");
      })
      .catch((error: unknown) => {
        if (cancelled) {
          return;
        }
        setPreview(null);
        if (error instanceof ApiRequestError && error.status === 404) {
          setState("not_found");
          setErrorText("该证据片段已不可用");
          return;
        }
        setState("error");
        setErrorText(error instanceof Error ? error.message : "加载证据片段失败");
      });

    return () => {
      cancelled = true;
    };
  }, [open, runId, evidenceId]);

  const title = preview?.doc_title || docTitle || "知识文档证据";

  return (
    <>
      <Dialog open={open} onOpenChange={onOpenChange}>
        <DialogContent
          data-testid="kb-evidence-preview-dialog"
          className="!flex h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] !max-w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden p-0 sm:h-[min(720px,85vh)] sm:w-[92vw] sm:!max-w-[900px]"
        >
          <div className="flex min-h-0 flex-1 flex-col">
            <DialogHeader className="shrink-0 border-b border-border-faint px-6 py-4">
              <DialogTitle className="flex items-center gap-2">
                <BookText className="size-4 text-muted-foreground" />
                <span className="truncate">{title}</span>
              </DialogTitle>
              <DialogDescription>查看本次 review 真正引用到的持久化知识库片段。</DialogDescription>
            </DialogHeader>

            <div className="flex shrink-0 flex-col gap-3 border-b border-border-faint px-6 py-3">
              <div className="flex flex-wrap items-center gap-2">
                <Badge variant="info">知识库证据</Badge>
                <span className="text-xs text-muted-foreground">{previewMetaLine(preview)}</span>
              </div>
              <div className="flex flex-wrap items-center gap-2">
                {preview?.original_preview_available ? (
                  <Button data-testid="kb-evidence-open-source-button" type="button" variant="outline" size="sm" onClick={() => setSourceDialogOpen(true)}>
                    <FileText className="mr-2 size-4" />
                    查看原始 PDF
                  </Button>
                ) : (
                  <div className="text-xs text-muted-foreground">
                    当前只保留了文本证据预览，未提供可打开的原始 PDF。
                  </div>
                )}
                {preview?.chunk_text ? (
                  <Button
                    data-testid="kb-evidence-copy-chunk-button"
                    type="button"
                    variant="ghost"
                    size="sm"
                    onClick={async () => {
                      try {
                        await navigator.clipboard.writeText(preview.chunk_text);
                        toast.success("已复制完整片段");
                      } catch {
                        toast.error("复制失败");
                      }
                    }}
                  >
                    <Copy className="mr-2 size-4" />
                    复制片段
                  </Button>
                ) : null}
              </div>
            </div>

            <div className="min-h-0 flex-1 overflow-hidden px-6 py-4">
              {state === "loading" || state === "idle" ? (
                <div className="h-full space-y-4">
                  <Skeleton className="h-5 w-40" />
                  <Skeleton className="h-24 w-full rounded-lg" />
                  <Skeleton className="h-[calc(100%-8rem)] min-h-[240px] w-full rounded-lg" />
                </div>
              ) : null}

              {state === "not_found" ? (
                <Alert variant="destructive">
                  <AlertCircle className="size-4" />
                  <AlertTitle>该证据片段已不可用</AlertTitle>
                  <AlertDescription>{errorText || "对应 chunk 已被移除或当前 run 不再可访问。"}</AlertDescription>
                </Alert>
              ) : null}

              {state === "error" ? (
                <Alert variant="destructive">
                  <AlertCircle className="size-4" />
                  <AlertTitle>加载证据片段失败</AlertTitle>
                  <AlertDescription>{errorText || "请稍后重试。"}</AlertDescription>
                </Alert>
              ) : null}

              {state === "ready" && preview ? (
                <div className="flex h-full min-h-0 flex-col gap-4">
                  <div className="rounded-lg border border-info-border bg-info-bg px-4 py-3 text-sm leading-6 text-info-fg">
                    上方是本条 finding 实际展示给 reviewer 的引用文本；下方是系统持久化保存的完整 chunk，用来帮助你核对该引用是否来自正确的知识库段落。
                  </div>

                  <div className="grid gap-3 sm:grid-cols-2 lg:grid-cols-4">
                    <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                      <div className="text-badge text-muted-foreground">来源</div>
                      <div className="mt-1 text-sm text-foreground">知识库文档</div>
                    </div>
                    <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                      <div className="text-badge text-muted-foreground">版本</div>
                      <div className="mt-1 text-sm text-foreground">{preview.doc_version || "-"}</div>
                    </div>
                    <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                      <div className="text-badge text-muted-foreground">页码</div>
                      <div className="mt-1 text-sm text-foreground">{preview.page_no ?? "-"}</div>
                    </div>
                    <div className="rounded-lg border border-border-faint bg-secondary px-4 py-3">
                      <div className="text-badge text-muted-foreground">段落</div>
                      <div className="mt-1 text-sm text-foreground">{preview.paragraph_id || "-"}</div>
                    </div>
                  </div>

                  <div className="rounded-lg border border-border-faint bg-card px-4 py-4">
                    <div className="flex items-center gap-2">
                      <div className="text-sm font-medium text-foreground">本条 evidence 的引用文本</div>
                      <Badge variant="secondary">quote</Badge>
                    </div>
                    <p className="mt-3 whitespace-pre-wrap break-words text-sm leading-6 text-muted-foreground">
                      {preview.quote_text || "-"}
                    </p>
                  </div>

                  <Separator />

                  <div className="flex min-h-0 flex-1 flex-col gap-2">
                    <div className="flex items-center gap-2">
                      <div className="text-sm font-medium text-foreground">持久化 chunk 内容</div>
                      <Badge variant="outline">chunk</Badge>
                    </div>
                    <div className="min-h-0 flex-1 overflow-y-auto rounded-lg border border-border-faint bg-secondary/20">
                      <div className="px-4 py-4 text-sm leading-7 text-foreground whitespace-pre-wrap break-words">
                        {preview.chunk_text}
                      </div>
                    </div>
                  </div>
                </div>
              ) : null}
            </div>
          </div>
        </DialogContent>
      </Dialog>

      {sourceDialogOpen ? (
        <DocumentSourcePreviewDialog
          open={sourceDialogOpen}
          onOpenChange={setSourceDialogOpen}
          runId={runId}
          sourceKind="kb"
          sourceId={preview?.source_id ?? null}
          initialPage={preview?.page_no ?? null}
          docTitle={preview?.doc_title ?? docTitle}
        />
      ) : null}
    </>
  );
}

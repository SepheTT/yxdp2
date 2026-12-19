"use client";

import { useEffect, useState } from "react";
import { AlertCircle, Download, FileText, Loader2 } from "lucide-react";
import { toast } from "sonner";

import { type KnowledgeSourceMeta } from "@/lib/api";
import {
  downloadKnowledgeSource,
  fetchKnowledgeSourceMeta,
  knowledgeSourceDownloadUrl,
  knowledgeSourceErrorText,
  type KnowledgeSourceOwner,
} from "@/lib/knowledge-source-preview";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { Button } from "@/components/ui/button";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
import { Skeleton } from "@/components/ui/skeleton";

import { CitationPdfPreview } from "./CitationPdfPreview";

type Props = {
  open: boolean;
  onOpenChange: (open: boolean) => void;
  owner: KnowledgeSourceOwner | null;
  sourceRef: string | null;
  initialPage?: number | null;
  docTitle?: string | null;
  excerpt?: string | null;
};

export function KnowledgeSourcePreviewDialog({ open, onOpenChange, owner, sourceRef, initialPage, docTitle, excerpt }: Props) {
  const [response, setResponse] = useState<{
    url: string;
    meta?: KnowledgeSourceMeta;
    error?: ReturnType<typeof knowledgeSourceErrorText>;
  } | null>(null);
  const [downloading, setDownloading] = useState(false);
  const url = owner && sourceRef ? knowledgeSourceDownloadUrl(owner, sourceRef) : "";
  const { meta, error } = response?.url === url ? response : {};
  const canDownload = meta || (error && !error.unavailable);
  const title = meta?.original_name || docTitle || "原文预览";

  useEffect(() => {
    setResponse(null);
    if (!open || !owner || !sourceRef) return;
    let active = true;
    void fetchKnowledgeSourceMeta(owner, sourceRef).then(result => {
      if (active) setResponse({ url, meta: result });
    }).catch(err => {
      if (active) setResponse({ url, error: knowledgeSourceErrorText(err) });
    });
    return () => { active = false; };
  }, [open, url]);

  async function handleDownload() {
    if (!owner || !sourceRef) return;
    setDownloading(true);
    try {
      await downloadKnowledgeSource(owner, sourceRef);
    } catch (err) {
      toast.error(knowledgeSourceErrorText(err).text);
    } finally {
      setDownloading(false);
    }
  }

  return <Dialog open={open} onOpenChange={onOpenChange}>
    <DialogContent data-testid="knowledge-source-preview-dialog"
      className="!flex h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] !max-w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden p-0 sm:h-[min(820px,88vh)] sm:w-[96vw] sm:!max-w-[1100px]">
      <DialogHeader className="shrink-0 border-b border-faint px-6 py-2.5 pr-12">
        <DialogTitle className="flex items-center gap-2">
          <FileText className="size-4 text-muted-foreground" />
          <span className="truncate">{title}</span>
        </DialogTitle>
        <DialogDescription className="sr-only">知识来源原文预览</DialogDescription>
      </DialogHeader>
      {canDownload && <div className="flex shrink-0 justify-end border-b border-faint px-6 py-1.5">
        <Button data-testid="knowledge-source-download-button" type="button" variant="outline" size="sm"
          onClick={() => void handleDownload()} disabled={downloading}>
          {downloading ? <Loader2 className="mr-2 size-4 animate-spin" /> : <Download className="mr-2 size-4" />}
          下载原文件
        </Button>
      </div>}
      <div className="min-h-0 flex-1 overflow-auto px-3 py-2">
        {excerpt && <details className="mb-2"><summary>已保存的摘录</summary><blockquote className="whitespace-pre-wrap p-2">{excerpt}</blockquote></details>}
        {error ? <Alert variant="destructive">
          <AlertCircle className="size-4" />
          <AlertTitle>{error.text}</AlertTitle>
        </Alert> : !meta ? <div className="h-full space-y-4">
          <Skeleton className="h-5 w-48" />
          <Skeleton className="h-[calc(100%-2.25rem)] min-h-[360px] w-full rounded-lg" />
        </div> : meta.preview_supported !== "pdf" ? <Alert>
          <AlertCircle className="size-4" />
          <AlertTitle>此文件请下载后查看</AlertTitle>
        </Alert> : owner && sourceRef && open ? <CitationPdfPreview key={url} owner={owner}
          sourceRef={sourceRef} meta={meta} initialPage={initialPage} title={title} /> : null}
      </div>
    </DialogContent>
  </Dialog>;
}

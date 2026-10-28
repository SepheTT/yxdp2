"use client";

import { useEffect, useMemo, useState } from "react";
import dynamic from "next/dynamic";
import { AlertCircle } from "lucide-react";

import { userHeaders, type KnowledgeSourceMeta } from "@/lib/api";
import {
  fetchKnowledgeSourceMeta,
  knowledgeSourceDownloadUrl,
  knowledgeSourceErrorText,
  type KnowledgeSourceOwner,
} from "@/lib/knowledge-source-preview";
import { Alert, AlertDescription, AlertTitle } from "@/components/ui/alert";
import { FileTypeBadge } from "@/components/knowledge-sources/FileTypeBadge";
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from "@/components/ui/dialog";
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
  /**
   * 直接给一份文档（不再用 owner+sourceRef 去换元信息）。
   *
   * 用户口径（2026-09-26）："查看原文，在我理解就是打开 PDF 原文" ——
   * 资料问答 / 增强核验这两条的来源不在 owner 那套身份体系里（资料问答只有 doc_id，
   * 增强核验的引用在 composable evidence 里），所以给它们开这一条直通入口：
   * url 是取原文件的接口（带鉴权头由 PdfPageViewer 自己 fetch），meta 由调用方给出。
   * 走这个分支时服务端权限校验、翻页、下载按钮都与既有那条完全一样。
   */
  documentSource?: { url: string; meta: KnowledgeSourceMeta } | null;
};

type PreviewState = "idle" | "loading" | "ready" | "download_only" | "not_found" | "render_error";

/** A stable primitive key for the effect deps — `owner` is a fresh object per render. */
function ownerKey(owner: KnowledgeSourceOwner | null): string {
  if (!owner) return "";
  if (owner.runtime === "chat") return `chat:${owner.sessionId}:${owner.messageId}`;
  if (owner.runtime === "skill_run") return `skill_run:${owner.runId}`;
  return `general_run:${owner.runId}`;
}

export function KnowledgeSourcePreviewDialog({
  open,
  onOpenChange,
  owner,
  sourceRef,
  initialPage,
  docTitle,
  documentSource = null,
}: KnowledgeSourcePreviewDialogProps) {
  const [meta, setMeta] = useState<KnowledgeSourceMeta | null>(null);
  const [state, setState] = useState<PreviewState>("idle");
  const [errorText, setErrorText] = useState<string | null>(null);
  const [pageNumber, setPageNumber] = useState(Math.max(1, initialPage ?? 1));

  const ownerRef = ownerKey(owner);
  const downloadUrl = useMemo(() => {
    if (!owner || !sourceRef) return "";
    return knowledgeSourceDownloadUrl(owner, sourceRef);
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [ownerRef, sourceRef]);
  const documentHeaders = useMemo(() => userHeaders(), []);

  useEffect(() => {
    setPageNumber(Math.max(1, initialPage ?? 1));
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [initialPage, ownerRef, sourceRef]);

  useEffect(() => {
    // 直通文档模式：元信息由调用方给出，不再请求 owner/sourceRef 那套 meta。
    if (!open) {
      setMeta(null);
      setState("idle");
      setErrorText(null);
      return;
    }
    if (documentSource) {
      setMeta(null);
      setErrorText(null);
      setState(documentSource.meta.preview_supported === "pdf" ? "ready" : "download_only");
      return;
    }
    if (!owner || !sourceRef) {
      setMeta(null);
      setState("idle");
      setErrorText(null);
      return;
    }

    let cancelled = false;
    setState("loading");
    setErrorText(null);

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
  }, [open, ownerRef, sourceRef, documentSource?.url]);

  function handlePdfLoadSuccess(nextNumPages: number | null) {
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

  const effectiveMeta = documentSource?.meta ?? meta;
  const effectiveUrl = documentSource?.url ?? downloadUrl;
  const title = effectiveMeta?.original_name || docTitle || "原文预览";

  /* 顶部：用户口径（2026-09-28）"头部这栏删了"，他列出的内容是
     「知识来源原文预览」（副标题 = DialogDescription）、application/pdf 徽标、大小、「PDF 在线预览」、
     上一页 / 第 N 页 / 下一页 / 页码输入 / 跳转 / 回到定位页、「下载原文件」—— 这些都删了。
     但**文件名标题保留**：用户随后明确"pdf 弹窗标题你别给我删呀，我上面发的那些内容可没说有标题"。
     因此 DialogTitle 仍然是可见的标题行（文件名 + 图标），DialogDescription 保留但 sr-only
     （Radix 要求 DialogContent 必须有标题与描述，否则无障碍告警；隐藏即不占位、不可见）。
     关闭按钮由 DialogContent 自带。 */
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent
        data-testid="knowledge-source-preview-dialog"
        className="!flex h-[calc(100dvh-2rem)] w-[calc(100vw-2rem)] !max-w-[calc(100vw-2rem)] flex-col gap-0 overflow-hidden p-0 sm:h-[min(880px,94vh)] sm:w-[96vw] sm:!max-w-[1100px]"
      >
        <DialogHeader className="shrink-0 border-b border-faint px-5 py-3">
          <DialogTitle className="flex items-center gap-2 text-base">
            {/* 标题前面的图标：用户口径（2026-09-28）"标题前面的图标换成我们新做的图标，
                就是引用文件的图标" —— 用引用卡片上那枚同一个文件类型徽标（FileTypeBadge），
                按文件名后缀取色与字样；认不出后缀时它自己回落到灰底文档图标。 */}
            <FileTypeBadge fileName={title} size="sm" />
            <span className="truncate">{title}</span>
          </DialogTitle>
          <DialogDescription className="sr-only">知识来源原文预览</DialogDescription>
        </DialogHeader>
        {/* 用户口径（2026-09-28）："PDF 预览组件层次嵌套好几个 div 里，能不能直接移到最父级然后做适配"
            —— 原来这一段的层级是【content > 内边距 div(viewportRef) > ScrollArea > 居中的 div > viewer
            的白色卡 > iframe】，共 5 层，而且 viewer 自带 520px 固定高，弹窗再大 PDF 也只有 520。
            现在：**PDF 直接作为 DialogContent 的子节点**（viewer 的 fill 模式，去掉白卡/内边距/固定高，
            跟着弹窗高度铺满），滚动交给 iframe 里的浏览器 PDF 阅读器；只在骨架屏与几种错误态时才需要一个
            带内边距的容器（同一层，不再往下嵌）。页宽不再用 ResizeObserver 去量，fill 模式由父级宽度决定。 */}
        {state === "ready" ? (
          <PdfPageViewer
            key={`${ownerRef}-${sourceRef ?? "ref"}-${effectiveMeta?.etag ?? "preview"}`}
            fill
            url={effectiveUrl}
            headers={documentHeaders}
            pageNumber={pageNumber}
            title={title}
            onDocumentLoadSuccess={handlePdfLoadSuccess}
            onDocumentLoadError={handlePdfLoadError}
          />
        ) : (
          <div className="min-h-0 flex-1 space-y-4 overflow-hidden p-4">
            {state === "loading" || state === "idle" ? (
              <>
                <Skeleton className="h-5 w-48" />
                <Skeleton className="h-[calc(100%-2.25rem)] min-h-[360px] w-full rounded-lg" />
              </>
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
                  <div>只有 PDF 原文能在这里预览，请到资料库下载该文件查看完整内容。</div>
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
          </div>
        )}
      </DialogContent>
    </Dialog>
  );
}

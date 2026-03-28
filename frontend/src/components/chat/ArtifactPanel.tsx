"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";
import {
  Artifact,
  ArtifactHeader,
  ArtifactTitle,
  ArtifactActions,
  ArtifactAction,
  ArtifactClose,
  ArtifactContent,
} from "@/components/ai-elements/artifact";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { Button } from "@/components/ui/button";
import { Copy, Download, CheckIcon, Pencil, Eye } from "lucide-react";
import dynamic from "next/dynamic";
import { CodeArtifact } from "./CodeArtifact";
import { MarkdownRenderer } from "./MarkdownRenderer";
import { wrapHtmlArtifact } from "./wrapHtmlArtifact";

import type { PlateArtifactApi } from "./PlateMarkdownRenderer";

// Lazy-load Plate to avoid bundling it on first page load
const PlateMarkdownRenderer = dynamic(
  () => import("./PlateMarkdownRenderer").then((m) => ({ default: m.PlateMarkdownRenderer })),
  { ssr: false, loading: () => <div className="p-4 text-sm text-muted-foreground">加载编辑器...</div> },
) as React.ComponentType<{ markdown: string; readOnly?: boolean; enableAI?: boolean; apiRef?: React.MutableRefObject<import("./PlateMarkdownRenderer").PlateArtifactApi | null> }>;

const FEATURE_PLATE = process.env.NEXT_PUBLIC_FEATURE_ARTIFACT_PLATE !== "false";
/** Max markdown size for Plate readonly rendering (bytes) */
const PLATE_READONLY_MAX = 200 * 1024;
/** Max markdown size for Plate editing */
const PLATE_EDIT_MAX = 100 * 1024;
import { useArtifactMessaging } from "./useArtifactMessaging";
import { ApiRequestError, downloadChatArtifact, fetchChatArtifactText } from "@/lib/api";
import { toast } from "sonner";
import {
  markdownToWordHtml,
  sanitizePlateHtmlForExport,
  wrapWordHtml,
  wrapPrintHtml,
  downloadBlob,
  printHtmlInIframe,
} from "@/lib/artifact-export";

/** Max chars rendered in panel; beyond this we truncate */
const PANEL_MAX_CHARS = 200_000;

export type ArtifactPanelData = {
  id: string;
  type: "code" | "html" | "markdown";
  code: string;
  language: string;
  title?: string;
  truncated?: boolean;
  interactive?: boolean; // true → iframe allows scripts (artifact mode)
  storedArtifact?: {
    runId: string;
    filename: string;
    summary?: string;
  };
};

type ArtifactPanelProps = {
  data: ArtifactPanelData;
  onClose: () => void;
};

export function ArtifactPanel({ data, onClose }: ArtifactPanelProps) {
  const [copied, setCopied] = useState(false);
  const [isEditing, setIsEditing] = useState(false);
  const [isStoredLoading, setIsStoredLoading] = useState(false);
  const [storedLoadError, setStoredLoadError] = useState<string | null>(null);
  const [storedRetryToken, setStoredRetryToken] = useState(0);
  const panelIframeRef = useRef<HTMLIFrameElement>(null);
  const plateApiRef = useRef<PlateArtifactApi>(null);
  const { height: panelHeight } = useArtifactMessaging(panelIframeRef, 520);

  // ─── State model ────────────────────────────────────────────
  // sourceContent: immutable original from backend (never overwritten by edits)
  // editedContent: mutable copy for editing (starts as sourceContent)
  const [sourceContent, setSourceContent] = useState(data.code);
  const [editedContent, setEditedContent] = useState(data.code);
  const isDirty = editedContent !== sourceContent;
  // Use Plate WYSIWYG for markdown editing when feature is enabled and doc is within size limit
  const usePlateEdit = FEATURE_PLATE && data.type === "markdown" && sourceContent.length <= PLATE_EDIT_MAX;

  // Reset when data changes
  useEffect(() => {
    setSourceContent(data.code);
    setEditedContent(data.code);
    setIsEditing(false);
    setStoredLoadError(null);
    setStoredRetryToken(0);
  }, [data.id, data.code]);

  // Load stored HTML artifact
  useEffect(() => {
    if (!data.storedArtifact || data.type !== "html") {
      setIsStoredLoading(false);
      return;
    }

    let cancelled = false;
    setIsStoredLoading(true);
    setStoredLoadError(null);

    fetchChatArtifactText(data.storedArtifact.runId, data.storedArtifact.filename)
      .then((html) => {
        if (cancelled) return;
        setSourceContent(html);
        setEditedContent(html);
      })
      .catch((err: unknown) => {
        if (cancelled) return;
        if (err instanceof ApiRequestError) {
          if (err.status === 401 || err.status === 403) {
            setStoredLoadError("无权访问该 artifact");
          } else if (err.status === 404) {
            setStoredLoadError("artifact 文件不存在");
          } else {
            setStoredLoadError(err.message || "artifact 加载失败");
          }
        } else {
          setStoredLoadError("artifact 加载失败");
        }
      })
      .finally(() => {
        if (!cancelled) setIsStoredLoading(false);
      });

    return () => {
      cancelled = true;
    };
  }, [data.id, data.storedArtifact, data.type, storedRetryToken]);

  const isTruncated = editedContent.length > PANEL_MAX_CHARS;
  const displayCode = isTruncated ? editedContent.slice(0, PANEL_MAX_CHARS) : editedContent;
  const canCopy = editedContent.length > 0;

  // ─── Actions ────────────────────────────────────────────────

  const handleCopy = useCallback(async () => {
    // In Plate edit mode, serialize from editor; otherwise use editedContent
    const text = (usePlateEdit && isEditing && plateApiRef.current)
      ? plateApiRef.current.serializeToMarkdown()
      : editedContent;
    if (!text) return;
    await navigator.clipboard.writeText(text);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }, [editedContent, isEditing, usePlateEdit]);

  // Download original version (sourceContent)
  const handleDownloadOriginal = useCallback(async () => {
    const extMap: Record<string, string> = { html: "html", markdown: "md" };
    const ext = extMap[data.type] || data.language || "txt";
    const filename = data.title
      ? `${data.title}.${ext}`
      : `artifact.${ext}`;
    if (data.storedArtifact) {
      try {
        await downloadChatArtifact(
          data.storedArtifact.runId,
          data.storedArtifact.filename,
          filename,
        );
      } catch (error) {
        toast.error(error instanceof Error ? error.message : "下载失败，您可能没有权限访问此文件");
      }
      return;
    }
    downloadBlob(new Blob([sourceContent], { type: "text/plain" }), filename);
  }, [data, sourceContent]);

  // Download current version (edited content)
  const handleDownloadCurrent = useCallback(() => {
    const content = (usePlateEdit && plateApiRef.current)
      ? plateApiRef.current.serializeToMarkdown()
      : editedContent;
    const extMap: Record<string, string> = { html: "html", markdown: "md" };
    const ext = extMap[data.type] || data.language || "txt";
    const filename = data.title
      ? `${data.title} (已编辑).${ext}`
      : `artifact-edited.${ext}`;
    downloadBlob(new Blob([content], { type: "text/plain" }), filename);
  }, [data, editedContent, usePlateEdit]);

  // Helper: get body HTML for export (Plate or legacy)
  const getExportHtml = useCallback(async (): Promise<string> => {
    // Plate edit mode: use editor's HTML serialization + sanitize for export
    if (usePlateEdit && plateApiRef.current) {
      const raw = await plateApiRef.current.serializeToHtml();
      return sanitizePlateHtmlForExport(raw);
    }
    // Legacy: markdown → simple HTML conversion
    if (data.type === "markdown") {
      return markdownToWordHtml(editedContent);
    }
    return editedContent;
  }, [usePlateEdit, data.type, editedContent]);

  // Word (.doc) export
  const handleDownloadWord = useCallback(async () => {
    const bodyHtml = await getExportHtml();
    const fullHtml = wrapWordHtml(bodyHtml, data.title);
    downloadBlob(
      new Blob(["\ufeff" + fullHtml], { type: "application/msword" }),
      `${data.title || "artifact"}.doc`,
    );
  }, [data.title, getExportHtml]);

  // PDF export — sandboxed iframe + print()
  const handleDownloadPDF = useCallback(async () => {
    const bodyHtml = await getExportHtml();
    printHtmlInIframe(wrapPrintHtml(bodyHtml, data.title));
  }, [data.title, getExportHtml]);

  const rawExt = data.type === "html" ? "html" : data.type === "markdown" ? "md" : (data.language || "txt");

  // ─── Render ─────────────────────────────────────────────────

  return (
    <Artifact>
      <ArtifactHeader>
        <div className="min-w-0">
          <ArtifactTitle className="truncate">
            {data.title || `${data.language} 代码`}
          </ArtifactTitle>
          {isTruncated && (
            <p className="text-xs text-warning-fg mt-0.5">已截断显示（{(PANEL_MAX_CHARS / 1000).toFixed(0)}K 字符上限）</p>
          )}
        </div>
        <ArtifactActions>
          <ArtifactAction
            tooltip={isEditing ? "预览" : "编辑"}
            icon={isEditing ? Eye : Pencil}
            onClick={() => setIsEditing(!isEditing)}
          />
          <ArtifactAction
            tooltip={copied ? "已复制" : (canCopy ? "复制" : "暂无可复制内容")}
            icon={copied ? CheckIcon : Copy}
            onClick={handleCopy}
          />
          {(data.type === "html" || data.type === "markdown") && !data.interactive ? (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button className="h-8 w-8 p-0 text-muted-foreground hover:text-foreground" size="sm" variant="ghost">
                  <Download className="h-4 w-4" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onClick={handleDownloadOriginal}>
                  原始版本 (.{rawExt})
                </DropdownMenuItem>
                {isDirty && (
                  <DropdownMenuItem onClick={handleDownloadCurrent}>
                    当前编辑版本 (.{rawExt})
                  </DropdownMenuItem>
                )}
                {isDirty && usePlateEdit && (
                  <DropdownMenuItem onClick={async () => {
                    const html = await getExportHtml();
                    downloadBlob(
                      new Blob([`<!DOCTYPE html><html><head><meta charset="utf-8"></head><body>${html}</body></html>`], { type: "text/html" }),
                      `${data.title || "artifact"} (已编辑).html`,
                    );
                  }}>
                    当前编辑版本 (.html)
                  </DropdownMenuItem>
                )}
                <DropdownMenuItem onClick={handleDownloadWord}>
                  Word (.doc)
                </DropdownMenuItem>
                <DropdownMenuItem onClick={handleDownloadPDF}>
                  PDF（打印）
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
          ) : (
            <ArtifactAction tooltip="下载" icon={Download} onClick={handleDownloadOriginal} />
          )}
          <ArtifactClose onClick={onClose} />
        </ArtifactActions>
      </ArtifactHeader>
      <ArtifactContent className="p-0 flex-1 flex flex-col overflow-hidden">
        {isStoredLoading && !!displayCode && (
          <div className="border-b border-zinc-200 bg-zinc-50 px-4 py-2 text-xs text-muted-foreground">
            正在重新加载 artifact 内容...
          </div>
        )}
        {storedLoadError && !!displayCode && (
          <div className="flex items-center justify-between gap-3 border-b border-amber-200 bg-amber-50 px-4 py-2">
            <p className="text-xs text-amber-700">{storedLoadError}</p>
            <Button
              size="sm"
              variant="outline"
              onClick={() => setStoredRetryToken((v) => v + 1)}
            >
              重试
            </Button>
          </div>
        )}
        {isStoredLoading && !displayCode ? (
          <div className="p-4 text-sm text-muted-foreground">
            正在加载 artifact 内容...
          </div>
        ) : storedLoadError && !displayCode ? (
          <div className="p-4 space-y-3">
            <p className="text-sm text-warning-fg">{storedLoadError}</p>
            {data.storedArtifact?.summary && (
              <p className="text-xs text-muted-foreground whitespace-pre-wrap">
                {data.storedArtifact.summary}
              </p>
            )}
            <Button
              size="sm"
              variant="outline"
              onClick={() => setStoredRetryToken((v) => v + 1)}
            >
              重试
            </Button>
          </div>
        ) : isEditing && !(usePlateEdit && data.type === "markdown") ? (
          <textarea
            value={editedContent}
            onChange={(e) => setEditedContent(e.target.value)}
            className="w-full h-full min-h-[400px] p-4 font-mono text-sm resize-none border-0 focus:outline-none bg-card"
          />
        ) : data.type === "html" ? (
          <iframe
            ref={panelIframeRef}
            srcDoc={data.interactive
              ? wrapHtmlArtifact(displayCode)
              : `<!DOCTYPE html><html><head><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline';"></head><body>${displayCode}</body></html>`
            }
            className="w-full border-0 bg-card flex-1"
            style={{ minHeight: "400px", height: data.interactive ? `${panelHeight}px` : "100%" }}
            sandbox={data.interactive ? "allow-scripts" : ""}
            title={data.interactive ? "Artifact Preview" : "HTML Preview"}
          />
        ) : data.type === "markdown" ? (
          usePlateEdit && isEditing ? (
            <div className="overflow-auto h-full">
              <div className="flex items-center gap-2 px-4 py-1.5 bg-blue-50 border-b border-blue-200 text-xs text-blue-700">
                <Pencil className="h-3 w-3" />
                WYSIWYG 编辑模式 — 直接点击内容即可编辑，选中文字可触发 AI 编辑
              </div>
              <div className="p-4 ring-1 ring-inset ring-blue-200 rounded-b-md min-h-[400px]">
                <PlateMarkdownRenderer apiRef={plateApiRef} markdown={sourceContent} readOnly={false} enableAI />
              </div>
            </div>
          ) : FEATURE_PLATE && sourceContent.length <= PLATE_READONLY_MAX ? (
            <div className="p-4 overflow-auto h-full">
              <PlateMarkdownRenderer markdown={displayCode} readOnly />
            </div>
          ) : (
            <div className="p-4 overflow-auto h-full">
              <MarkdownRenderer content={displayCode} />
            </div>
          )
        ) : (
          <CodeArtifact
            code={displayCode}
            language={data.language}
            title={data.title}
          />
        )}
      </ArtifactContent>
    </Artifact>
  );
}

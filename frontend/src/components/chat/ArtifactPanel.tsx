"use client";

import React, { Suspense, lazy, useCallback, useEffect, useMemo, useRef, useState } from "react";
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
import { CodeArtifact } from "./CodeArtifact";
import { MarkdownRenderer } from "./MarkdownRenderer";
import { RichArtifactView } from "./rich-artifacts";
import { wrapHtmlArtifact } from "./wrapHtmlArtifact";
import { isSilentEmptyFetch, shouldKeepOptimisticArtifactContent } from "./artifact-panel-content";

import type { PlateArtifactApi } from "./PlateMarkdownRenderer";
import type { RichArtifactEntry } from "@/lib/rich-artifacts";
import {
  richArtifactCopyTooltip,
  richArtifactDownloadTooltip,
  shouldShowRichArtifactCopyAction,
  shouldShowRichArtifactDownloadAction,
} from "@/lib/rich-artifact-ui";

type PlateMarkdownRendererProps = {
  markdown: string;
  readOnly?: boolean;
  enableAI?: boolean;
  apiRef?: React.MutableRefObject<import("./PlateMarkdownRenderer").PlateArtifactApi | null>;
  onContentDirty?: () => void;
};

const PlateMarkdownRendererLazy = lazy(
  () => import("./PlateMarkdownRenderer").then((m) => ({ default: m.PlateMarkdownRenderer })),
);

function PlateMarkdownRenderer(props: PlateMarkdownRendererProps) {
  return (
    <Suspense fallback={<div className="p-4 text-sm text-muted-foreground">加载编辑器...</div>}>
      <PlateMarkdownRendererLazy {...props} />
    </Suspense>
  );
}

const FEATURE_PLATE = process.env.NEXT_PUBLIC_FEATURE_ARTIFACT_PLATE !== "false";
/** Max markdown size for Plate editing */
const PLATE_EDIT_MAX = 100 * 1024;
import { useArtifactMessaging } from "./useArtifactMessaging";
import {
  ApiRequestError,
  downloadChatArtifact,
  fetchChatArtifactText,
  fetchArtifactContent,
  fetchArtifactVersions,
  saveArtifactEdit,
  type ArtifactVersionEntry,
} from "@/lib/api";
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

function liveStatusText(status?: ArtifactPanelData["liveStatus"]): string {
  switch (status) {
    case "finalizing":
      return "正在整理为最终文档";
    case "finalized":
      return "已生成 Artifact";
    case "error":
      return "生成失败，已保留当前预览";
    case "cancelled":
      return "已取消，已保留当前预览";
    case "running":
    default:
      return "正在生成文档草稿";
  }
}

export type ArtifactPanelData = {
  id: string;
  /** v5: "text" added to the union — previewed as plain <pre>, not CodeArtifact */
  type: "code" | "html" | "markdown" | "text" | "svg";
  code: string;
  language: string;
  title?: string;
  truncated?: boolean;
  interactive?: boolean; // true → iframe allows scripts (artifact mode)
  /** v5: artifact index id. "live-<msgId>-0" prefix means temporary (pre-persistence) → read-only */
  artifactId?: string;
  currentVersion?: number;
  editable?: boolean;
  livePreviewId?: string;
  liveStatus?: "running" | "finalizing" | "finalized" | "error" | "cancelled";
  liveArtifactPath?: string;
  storedArtifact?: {
    runId: string;
    filename: string;
    summary?: string;
  };
  richArtifact?: RichArtifactEntry;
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

  // v5: version state
  const isLiveArtifact = !!data.artifactId && data.artifactId.startsWith("live-");
  const isPersistedArtifact = !!data.artifactId && !isLiveArtifact;
  const isRichArtifact = !!data.richArtifact;
  const [currentVersion, setCurrentVersion] = useState<number>(data.currentVersion || 1);
  const [baseVersion, setBaseVersion] = useState<number>(data.currentVersion || 1);
  const [viewingVersion, setViewingVersion] = useState<number | null>(null);
  const [versions, setVersions] = useState<ArtifactVersionEntry[]>([]);
  const [versionsLoading, setVersionsLoading] = useState(false);
  const [versionsError, setVersionsError] = useState<string | null>(null);
  const [versionsReload, setVersionsReload] = useState(0);
  const isViewingOld = viewingVersion != null && viewingVersion !== currentVersion;
  const canEditNewVersion = !isRichArtifact && isPersistedArtifact && (data.editable ?? false) && !isViewingOld;
  const liveReadOnly = isLiveArtifact;
  const liveStatusLabel = liveStatusText(data.liveStatus);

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
    setCurrentVersion(data.currentVersion || 1);
    setBaseVersion(data.currentVersion || 1);
    setViewingVersion(null);
    setVersions([]);
  }, [data.id, data.code, data.currentVersion]);

  // Persisted artifacts should always hydrate from the authoritative artifact API,
  // not from the stale message/tool_result snapshot that opened the panel.
  useEffect(() => {
    if (!isPersistedArtifact || !data.artifactId) return;
    let cancelled = false;
    fetchArtifactContent(data.artifactId)
      .then((resp) => {
        if (cancelled) return;
        setCurrentVersion(resp.version_number);
        setBaseVersion(resp.version_number);
        if (viewingVersion == null || viewingVersion === resp.version_number) {
          if (shouldKeepOptimisticArtifactContent({
            fetchedContent: resp.content_text,
            optimisticContent: data.code,
          })) {
            setStoredLoadError("Artifact 内容暂时为空，已保留打开时的预览内容。");
            return;
          }
          if (isSilentEmptyFetch(resp.content_text, data.code)) {
            setStoredLoadError("内容暂时不可用，可能已被清理。请重新生成或查看消息原文。");
            return;
          }
          setStoredLoadError(null);
          setSourceContent(resp.content_text);
          setEditedContent(resp.content_text);
        }
      })
      .catch(async () => {
        // Keep the optimistic panel payload as a fallback if the authoritative fetch fails.
        // For persisted stored_html artifacts, fall back to the original run file so the
        // panel doesn't render empty while the content API is unavailable.
        if (!data.storedArtifact || data.type !== "html") return;
        try {
          const html = await fetchChatArtifactText(
            data.storedArtifact.runId,
            data.storedArtifact.filename,
          );
          if (cancelled) return;
          setSourceContent(html);
          setEditedContent(html);
        } catch {
          // swallow and leave the optimistic payload in place
        }
      });
    return () => {
      cancelled = true;
    };
  }, [data.artifactId, isPersistedArtifact, viewingVersion]);

  // Load versions list for persisted artifacts (non-live)
  useEffect(() => {
    if (!isPersistedArtifact || !data.artifactId) return;
    let cancelled = false;
    setVersionsLoading(true);
    setVersionsError(null);
    fetchArtifactVersions(data.artifactId, 1, 50)
      .then((resp) => {
        if (cancelled) return;
        setVersions(resp.versions);
      })
      .catch(() => {
        if (!cancelled) setVersionsError("加载结果版本列表失败，请重试");
      })
      .finally(() => {
        if (!cancelled) setVersionsLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [data.artifactId, isPersistedArtifact, currentVersion, versionsReload]);

  // When the user picks a specific version, fetch its content and put it into the
  // source/edited state as read-only material.
  useEffect(() => {
    if (!isPersistedArtifact || !data.artifactId) return;
    if (viewingVersion == null || viewingVersion === currentVersion) return;
    let cancelled = false;
    fetchArtifactContent(data.artifactId, viewingVersion)
      .then((resp) => {
        if (cancelled) return;
        setSourceContent(resp.content_text);
        setEditedContent(resp.content_text);
        setIsEditing(false);
      })
      .catch((err) => {
        if (cancelled) return;
        toast.error(err instanceof Error ? err.message : "加载历史版本失败");
      });
    return () => {
      cancelled = true;
    };
  }, [data.artifactId, isPersistedArtifact, viewingVersion, currentVersion]);

  // Save user edit — POST a new version with optimistic locking.
  const handleSaveEdit = useCallback(async () => {
    if (!isPersistedArtifact || !data.artifactId) return;
    const latest = (usePlateEdit && plateApiRef.current)
      ? plateApiRef.current.serializeToMarkdown()
      : editedContent;
    try {
      const resp = await saveArtifactEdit(data.artifactId, latest, baseVersion);
      toast.success(`已保存为 v${resp.version_number}`);
      setCurrentVersion(resp.version_number);
      setBaseVersion(resp.version_number);
      setSourceContent(latest);
      setEditedContent(latest);
      setIsEditing(false);
      // The version effect refreshes the list when currentVersion changes.
    } catch (err) {
      if (err instanceof ApiRequestError && err.status === 409) {
        toast.error("内容已被更新，请刷新后重试");
      } else {
        toast.error(err instanceof Error ? err.message : "保存失败");
      }
    }
  }, [baseVersion, data.artifactId, editedContent, isPersistedArtifact, usePlateEdit]);

  // Load stored HTML or SVG artifact
  useEffect(() => {
    if (!data.storedArtifact || (data.type !== "html" && data.type !== "svg") || isPersistedArtifact) {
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
  }, [data.id, data.storedArtifact, data.type, isPersistedArtifact, storedRetryToken]);

  const isTruncated = editedContent.length > PANEL_MAX_CHARS;
  const displayCode = isTruncated ? editedContent.slice(0, PANEL_MAX_CHARS) : editedContent;
  const canCopy = !isRichArtifact && editedContent.length > 0;
  const richFallbackName = data.richArtifact ? richArtifactFallbackName(data.richArtifact, data.title) : "artifact";
  const showRichCopyAction = shouldShowRichArtifactCopyAction(data.richArtifact);
  const showRichDownloadAction = shouldShowRichArtifactDownloadAction(data.richArtifact);

  // ─── Actions ────────────────────────────────────────────────

  const handleCopy = useCallback(async () => {
    // In Plate edit mode, serialize from editor; otherwise use editedContent
    const text = (usePlateEdit && isEditing && plateApiRef.current)
      ? plateApiRef.current.serializeToMarkdown()
      : editedContent;
    if (!text) return;
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
      toast.error("复制结果失败，请重试或手动选中文字复制");
    }
  }, [editedContent, isEditing, usePlateEdit]);

  const handleCopyRichArtifact = useCallback(async () => {
    if (!data.richArtifact) return;
    const text = buildRichArtifactCopyText(data.richArtifact, sourceContent);
    if (!text) {
      toast.error("暂无可复制内容");
      return;
    }
    try {
      await navigator.clipboard.writeText(text);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch {
      setCopied(false);
      toast.error("复制结果失败，请重试或手动选中文字复制");
    }
  }, [data.richArtifact, sourceContent]);

  const handleDownloadRichFallback = useCallback(async () => {
    if (!data.richArtifact) return;
    if (data.storedArtifact) {
      try {
        await downloadChatArtifact(
          data.storedArtifact.runId,
          data.storedArtifact.filename,
          richFallbackName,
        );
      } catch (error) {
        toast.error(error instanceof Error ? error.message : "下载失败，您可能没有权限访问此文件");
      }
      return;
    }
    if (!sourceContent) {
      toast.error(data.richArtifact.artifactType === "file" ? "请在会话文件中下载原始文件" : "完整内容仍在加载或不可预览");
      return;
    }
    downloadBlob(new Blob([sourceContent], { type: "text/plain;charset=utf-8" }), richFallbackName);
  }, [data.richArtifact, data.storedArtifact, richFallbackName, sourceContent]);

  // Download original version (sourceContent)
  const handleDownloadOriginal = useCallback(async () => {
    const extMap: Record<string, string> = { html: "html", markdown: "md", svg: "svg" };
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
    const extMap: Record<string, string> = { html: "html", markdown: "md", svg: "svg" };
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

  const rawExt =
    data.type === "html" ? "html"
    : data.type === "markdown" ? "md"
    : data.type === "svg" ? "svg"
    : data.type === "text" ? "txt"
    : (data.language || "txt");

  // ─── Render ─────────────────────────────────────────────────

  return (
    <Artifact
      data-testid="artifact-panel"
      data-artifact-id={data.artifactId}
      data-live-preview-id={data.livePreviewId}
      data-live-status={data.liveStatus}
      data-rich-artifact-renderer={data.richArtifact?.renderer}
      data-rich-artifact-surface={data.richArtifact?.artifactType}
    >
      <ArtifactHeader>
        <div className="min-w-0">
          <ArtifactTitle className="truncate">
            {data.title || `${data.language} 代码`}
          </ArtifactTitle>
          {isTruncated && (
            <p className="text-xs text-warning-fg mt-0.5">已截断显示（{(PANEL_MAX_CHARS / 1000).toFixed(0)}K 字符上限）</p>
          )}
          {/* v5: version indicator */}
          {isPersistedArtifact && (
            <div className="mt-0.5 flex items-center gap-2">
              <DropdownMenu>
                <DropdownMenuTrigger asChild>
                  <button
                    type="button"
                    className="text-xs text-muted-foreground hover:text-foreground px-1.5 py-0.5 rounded border border-border"
                  >
                    v{viewingVersion ?? currentVersion}{isViewingOld ? "（只读）" : ""} ▾
                  </button>
                </DropdownMenuTrigger>
                <DropdownMenuContent align="start" className="max-h-64 overflow-auto">
                  {versionsLoading && <DropdownMenuItem disabled>加载中...</DropdownMenuItem>}
                  {!versionsLoading && versionsError && (
                    <>
                      <DropdownMenuItem disabled>{versionsError}</DropdownMenuItem>
                      <DropdownMenuItem onSelect={(event) => {
                        event.preventDefault();
                        setVersionsReload((value) => value + 1);
                      }}>重试加载版本</DropdownMenuItem>
                    </>
                  )}
                  {!versionsLoading && !versionsError && versions.length === 0 && (
                    <DropdownMenuItem disabled>暂无历史版本</DropdownMenuItem>
                  )}
                  {!versionsLoading && !versionsError && versions.map((v) => (
                    <DropdownMenuItem
                      key={v.version_number}
                      onClick={() => setViewingVersion(v.version_number === currentVersion ? null : v.version_number)}
                    >
                      v{v.version_number} · {v.edit_source === "system" ? "系统生成" : "用户编辑"}
                    </DropdownMenuItem>
                  ))}
                </DropdownMenuContent>
              </DropdownMenu>
              {isViewingOld && (
                <button
                  type="button"
                  className="text-xs text-muted-foreground hover:text-foreground underline"
                  onClick={() => setViewingVersion(null)}
                >
                  回到最新
                </button>
              )}
            </div>
          )}
          {liveReadOnly && (
            <div className="mt-1 space-y-0.5">
              <p className="text-xs text-muted-foreground" data-testid="artifact-live-status">临时预览 · {liveStatusLabel}</p>
              {data.liveArtifactPath ? (
                <p className="truncate text-xs text-muted-foreground">{data.liveArtifactPath}</p>
              ) : null}
            </div>
          )}
        </div>
        <ArtifactActions>
          {isDirty && canEditNewVersion && isEditing && (
            <Button size="sm" onClick={handleSaveEdit}>
              保存为新版本
            </Button>
          )}
          {isRichArtifact ? (
            <>
              {showRichCopyAction ? (
                <ArtifactAction
                  tooltip={richArtifactCopyTooltip(data.richArtifact, copied)}
                  icon={copied ? CheckIcon : Copy}
                  onClick={handleCopyRichArtifact}
                />
              ) : null}
              {showRichDownloadAction ? (
                <ArtifactAction
                  data-testid={data.richArtifact?.artifactType === "file" ? "rich-artifact-primary-download" : "rich-artifact-fallback-download"}
                  tooltip={richArtifactDownloadTooltip(data.richArtifact)}
                  icon={Download}
                  onClick={handleDownloadRichFallback}
                />
              ) : null}
            </>
          ) : (
            <ArtifactAction
              tooltip={
                liveReadOnly
                  ? "临时预览为只读"
                  : isViewingOld
                    ? "历史版本为只读，回到最新版本后可编辑"
                    : isEditing ? "预览" : "编辑"
              }
              icon={isEditing ? Eye : Pencil}
              onClick={() => {
                if (liveReadOnly || isViewingOld) return;
                setIsEditing(!isEditing);
              }}
            />
          )}
          {!isRichArtifact ? (
            <ArtifactAction
              tooltip={copied ? "已复制" : (canCopy ? "复制" : "暂无可复制内容")}
              icon={copied ? CheckIcon : Copy}
              onClick={handleCopy}
            />
          ) : null}
          {!isRichArtifact && (data.type === "html" || data.type === "markdown") && !data.interactive ? (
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
          ) : !isRichArtifact ? (
            <ArtifactAction tooltip="下载" icon={Download} onClick={handleDownloadOriginal} />
          ) : null}
          <ArtifactClose onClick={onClose} />
        </ArtifactActions>
      </ArtifactHeader>
      <ArtifactContent className="p-0 flex-1 flex flex-col overflow-hidden">
        {liveReadOnly && !displayCode ? (
          <div className="flex h-full min-h-[320px] flex-col items-center justify-center gap-3 p-8 text-center">
            <div className="rounded-sm border border-faint bg-surface-subtle px-3 py-1.5 text-xs text-muted-foreground">
              {liveStatusLabel}
            </div>
            <div className="space-y-1">
              <p className="text-sm font-medium text-foreground">{data.title || "生成结果"}</p>
              {data.liveArtifactPath ? (
                <p className="text-xs text-muted-foreground">{data.liveArtifactPath}</p>
              ) : null}
            </div>
            <p className="max-w-[34ch] text-xs leading-5 text-muted-foreground">
              结果正在准备为只读 Artifact。完成后会切换到持久版本；关闭面板不会影响最终文件入口。
            </p>
          </div>
        ) : isStoredLoading && !!displayCode && (
          <div className="border-b border-faint bg-secondary px-4 py-2 text-xs text-muted-foreground">
            正在重新加载 artifact 内容...
          </div>
        )}
        {storedLoadError && !!displayCode && (
          <div className="flex items-center justify-between gap-3 border-b border-warning-border bg-warning-bg px-4 py-2">
            <p className="text-xs text-warning-fg">{storedLoadError}</p>
            <Button
              size="sm"
              variant="outline"
              onClick={() => setStoredRetryToken((v) => v + 1)}
            >
              重试
            </Button>
          </div>
        )}
        {data.richArtifact ? (
          <div className="h-full overflow-auto p-4">
            <RichArtifactView entry={data.richArtifact} sourceContent={sourceContent} />
          </div>
        ) : isStoredLoading && !displayCode ? (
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
            key={displayCode.length}
            ref={panelIframeRef}
            srcDoc={data.interactive
              ? wrapHtmlArtifact(displayCode)
              : `<!DOCTYPE html><html><head><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline';"><style>html,body{margin:0;padding:0;max-width:100%;overflow-x:hidden;background:transparent}*{box-sizing:border-box;max-width:100%}img,svg,canvas,video,iframe,embed,object{max-width:100%!important;height:auto!important}pre,code{white-space:pre-wrap;overflow-wrap:anywhere;word-break:break-word}table{width:100%!important;table-layout:fixed}th,td{overflow-wrap:anywhere;word-break:break-word}</style></head><body>${displayCode}</body></html>`
            }
            className="w-full border-0 bg-card flex-1"
            style={{ minHeight: "400px", height: data.interactive ? `${panelHeight}px` : "100%" }}
            sandbox={data.interactive ? "allow-scripts" : ""}
            title={data.interactive ? "Artifact Preview" : "HTML Preview"}
          />
        ) : data.type === "svg" ? (
          <iframe
            key={displayCode.length}
            srcDoc={`<!DOCTYPE html><html><head><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline';"><style>html,body{margin:0;padding:0;height:100%;display:flex;align-items:center;justify-content:center;background:transparent;overflow:auto}svg{max-width:100%;max-height:100%;width:auto;height:auto;display:block}</style></head><body>${displayCode}</body></html>`}
            className="w-full border-0 bg-card flex-1"
            style={{ minHeight: "400px", height: "100%" }}
            sandbox=""
            title="SVG Preview"
          />
        ) : data.type === "markdown" ? (
          usePlateEdit && isEditing ? (
            <div className="h-full overflow-y-auto overflow-x-hidden">
              <div className="flex items-center gap-2 px-4 py-1.5 bg-info-bg border-b border-info-border text-xs text-info-fg">
                <Pencil className="h-3 w-3" />
                WYSIWYG 编辑模式 — 直接点击内容即可编辑，选中文字可触发 AI 编辑
              </div>
              <div className="min-h-[400px] rounded-b-md p-4 ring-1 ring-inset ring-info-border">
                <PlateMarkdownRenderer apiRef={plateApiRef} markdown={sourceContent} readOnly={false} enableAI />
              </div>
            </div>
          ) : (
            <div className="h-full overflow-y-auto overflow-x-hidden p-4">
              <MarkdownRenderer
                content={displayCode}
                className="prose max-w-none overflow-x-hidden prose-table:w-full prose-table:table-fixed prose-table:text-[13px] prose-th:px-3 prose-th:py-2.5 prose-td:px-3 prose-td:py-2.5 prose-th:break-words prose-td:break-words prose-pre:whitespace-pre-wrap prose-pre:break-words prose-code:break-words"
              />
            </div>
          )
        ) : data.type === "text" ? (
          <pre
            data-testid="artifact-text-preview"
            className="h-full overflow-y-auto overflow-x-hidden whitespace-pre-wrap break-words bg-card p-4 font-sans text-sm leading-6 text-foreground [overflow-wrap:anywhere]"
          >
            {displayCode}
          </pre>
        ) : (
          <CodeArtifact
            code={displayCode}
            language={data.language}
            title={data.title}
            wrapLongLines
          />
        )}
      </ArtifactContent>
    </Artifact>
  );
}

function buildRichArtifactCopyText(entry: RichArtifactEntry, fallbackContent: string): string {
  if (entry.source.kind === "inline_table") {
    const { columns, rows } = entry.source.spec;
    const header = columns.map((column) => column.label).join("\t");
    const body = rows.map((row) => (
      columns.map((column) => richCellToText(row[column.key])).join("\t")
    ));
    return [entry.title, "", header, ...body].join("\n");
  }
  if (entry.source.kind === "inline_chart") {
    return JSON.stringify({
      title: entry.title,
      chart_kind: entry.source.spec.chart_kind,
      data: entry.source.spec.data,
      encoding: entry.source.spec.encoding,
    }, null, 2);
  }
  if (fallbackContent) return fallbackContent;
  return `${entry.title}\n${entry.source.path}`;
}

function richCellToText(value: unknown): string {
  if (value === null || value === undefined) return "";
  return String(value).replace(/\t/g, " ").replace(/\r?\n/g, " ");
}

function richArtifactFallbackName(entry: RichArtifactEntry, title?: string): string {
  const source = entry.fallback || (entry.source.kind === "path" ? entry.source : undefined);
  const rawName = source?.title || source?.path || title || entry.title || "artifact";
  const fallback = rawName.split("/").filter(Boolean).pop() || "artifact";
  if (fallback.includes(".")) return fallback;
  if (entry.artifactType === "table" || entry.artifactType === "chart" || entry.artifactType === "document") return `${fallback}.md`;
  return fallback;
}

"use client";

import { Code2, Download, Eye, FileCode2, FileText, Globe, FileType, Image as ImageIcon } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { ArtifactMeta } from "@/lib/api";
import type { ArtifactPanelData } from "./ArtifactPanel";

type ArtifactEntryCardProps = {
  meta: ArtifactMeta;
  subtitle?: string;
  typeLabel?: string;
  previewable?: boolean;
  onOpen?: (data: ArtifactPanelData) => void;
  onDownload?: () => void;
};

/** SVG detection — explicit content_type OR title ends in .svg (legacy data may
 *  have content_type="code" from before _VALID_CONTENT_TYPES included "svg"). */
function _isSvg(meta: ArtifactMeta): boolean {
  if (meta.content_type === "svg") return true;
  return typeof meta.title === "string" && meta.title.toLowerCase().endsWith(".svg");
}

function _iconFor(meta: ArtifactMeta, previewable: boolean) {
  if (!previewable) return FileType;
  if (_isSvg(meta)) return ImageIcon;
  const contentType = meta.content_type;
  if (contentType === "markdown") return FileText;
  if (contentType === "html") return Globe;
  if (contentType === "code") return FileCode2;
  return FileType; // text
}

function _typeLabel(meta: ArtifactMeta, previewable: boolean): string {
  if (!previewable) return "File";
  if (_isSvg(meta)) return "SVG";
  switch (meta.content_type) {
    case "markdown":
      return "Markdown";
    case "html":
      return "HTML";
    case "code":
      return "Code";
    case "text":
      return "Text";
    default:
      return "Document";
  }
}

/** Compact entry card for a persisted session_artifact. Used in SessionFilesPanel
 *  and (optionally) inline in the chat stream. */
export function ArtifactEntryCard({
  meta,
  subtitle,
  typeLabel,
  previewable = true,
  onOpen,
  onDownload,
}: ArtifactEntryCardProps) {
  const Icon = _iconFor(meta, previewable);
  const isSvg = _isSvg(meta);

  function _openAs(overrideType?: ArtifactPanelData["type"], overrideLanguage?: string) {
    if (!previewable || !onOpen) return;
    const defaultType: ArtifactPanelData["type"] = isSvg
      ? "svg"
      : meta.content_type === "html"
        ? "html"
        : meta.content_type === "markdown"
          ? "markdown"
          : meta.content_type === "text"
            ? "text"
            : "code";
    const type = overrideType ?? defaultType;
    onOpen({
      id: meta.artifact_id,
      artifactId: meta.artifact_id,
      currentVersion: meta.current_version,
      editable: meta.editable,
      type,
      code: "", // ArtifactPanel will fetch latest content via fetchArtifactContent
      language: overrideLanguage ?? (isSvg ? "svg" : meta.content_type),
      title: meta.title,
      interactive: type === "html",
    });
  }

  const handleClick = () => _openAs();
  const handleViewSource = () => _openAs("code", "xml");

  const body = (
    <div className="flex min-w-0 flex-1 items-center gap-3">
      <div className="flex h-9 w-9 items-center justify-center rounded-md bg-secondary text-muted-foreground group-hover:text-foreground">
        <Icon className="h-5 w-5" />
      </div>
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm font-medium text-foreground">{meta.title}</div>
        <div className="truncate text-xs text-muted-foreground">
          {typeLabel ?? _typeLabel(meta, previewable)}
          {subtitle ? ` · ${subtitle}` : ""}
        </div>
      </div>
    </div>
  );

  const canPreview = previewable && !!onOpen;

  return (
    <div className="group flex items-center gap-2 rounded-[12px] border border-border bg-white px-3 py-2.5">
      {canPreview ? (
        <button
          type="button"
          onClick={handleClick}
          className="flex min-w-0 flex-1 items-center text-left transition hover:bg-secondary/60 rounded-md"
        >
          {body}
        </button>
      ) : (
        body
      )}
      {canPreview && isSvg ? (
        <Button
          type="button"
          size="sm"
          variant="ghost"
          className="h-8 w-8 shrink-0 p-0 text-muted-foreground hover:text-foreground"
          onClick={handleViewSource}
          aria-label="查看源代码"
          title="查看源代码"
        >
          <Code2 className="h-4 w-4" />
        </Button>
      ) : null}
      {canPreview ? (
        <Button
          type="button"
          size="sm"
          variant="ghost"
          className="h-8 w-8 shrink-0 p-0 text-muted-foreground hover:text-foreground"
          onClick={handleClick}
          aria-label="预览 artifact"
          title="预览"
        >
          <Eye className="h-4 w-4" />
        </Button>
      ) : null}
      {onDownload ? (
        <Button
          type="button"
          size="sm"
          variant="ghost"
          className="h-8 w-8 shrink-0 p-0 text-muted-foreground hover:text-foreground"
          onClick={onDownload}
          aria-label="下载 artifact"
          title="下载"
        >
          <Download className="h-4 w-4" />
        </Button>
      ) : null}
    </div>
  );
}

export default ArtifactEntryCard;

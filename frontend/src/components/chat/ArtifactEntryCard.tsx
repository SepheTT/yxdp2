"use client";

import { Download, FileCode2, FileText, Globe, FileType } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { ArtifactMeta } from "@/lib/api";
import type { ArtifactPanelData } from "./ArtifactPanel";

type ArtifactEntryCardProps = {
  meta: ArtifactMeta;
  subtitle?: string;
  previewable?: boolean;
  onOpen?: (data: ArtifactPanelData) => void;
  onDownload?: () => void;
};

function _iconFor(contentType: ArtifactMeta["content_type"], previewable: boolean) {
  if (!previewable) return FileType;
  if (contentType === "markdown") return FileText;
  if (contentType === "html") return Globe;
  if (contentType === "code") return FileCode2;
  return FileType; // text
}

function _typeLabel(contentType: ArtifactMeta["content_type"], previewable: boolean): string {
  if (!previewable) return "File";
  switch (contentType) {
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
  previewable = true,
  onOpen,
  onDownload,
}: ArtifactEntryCardProps) {
  const Icon = _iconFor(meta.content_type, previewable);

  function handleClick() {
    if (!previewable || !onOpen) return;
    onOpen({
      id: meta.artifact_id,
      artifactId: meta.artifact_id,
      currentVersion: meta.current_version,
      editable: meta.editable,
      type:
        meta.content_type === "html"
          ? "html"
          : meta.content_type === "markdown"
            ? "markdown"
            : meta.content_type === "text"
              ? "text"
              : "code",
      code: "", // ArtifactPanel will fetch latest content via fetchArtifactContent
      language: meta.content_type,
      title: meta.title,
      interactive: meta.content_type === "html",
    });
  }

  const body = (
    <div className="flex min-w-0 flex-1 items-center gap-3">
      <div className="flex h-9 w-9 items-center justify-center rounded-md bg-secondary text-muted-foreground group-hover:text-foreground">
        <Icon className="h-5 w-5" />
      </div>
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm font-medium text-foreground">{meta.title}</div>
        <div className="truncate text-xs text-muted-foreground">
          {_typeLabel(meta.content_type, previewable)}
          {subtitle ? ` · ${subtitle}` : ""}
        </div>
      </div>
    </div>
  );

  return (
    <div className="group flex items-center gap-2 rounded-[12px] border border-border bg-white px-3 py-2.5">
      {previewable && onOpen ? (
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

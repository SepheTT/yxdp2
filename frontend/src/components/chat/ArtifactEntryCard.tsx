"use client";

import { FileCode2, FileText, Globe, FileType } from "lucide-react";
import type { ArtifactMeta } from "@/lib/api";
import type { ArtifactPanelData } from "./ArtifactPanel";

type ArtifactEntryCardProps = {
  meta: ArtifactMeta;
  subtitle?: string;
  onOpen?: (data: ArtifactPanelData) => void;
};

function _iconFor(contentType: ArtifactMeta["content_type"]) {
  if (contentType === "markdown") return FileText;
  if (contentType === "html") return Globe;
  if (contentType === "code") return FileCode2;
  return FileType; // text
}

function _typeLabel(contentType: ArtifactMeta["content_type"]): string {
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
export function ArtifactEntryCard({ meta, subtitle, onOpen }: ArtifactEntryCardProps) {
  const Icon = _iconFor(meta.content_type);

  function handleClick() {
    if (!onOpen) return;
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
    });
  }

  return (
    <button
      type="button"
      onClick={handleClick}
      className="group flex items-center gap-3 w-full rounded-lg border border-border bg-card px-3 py-2.5 text-left hover:border-foreground/40 hover:bg-muted/40 transition"
    >
      <div className="flex h-9 w-9 items-center justify-center rounded-md bg-muted text-muted-foreground group-hover:text-foreground">
        <Icon className="h-5 w-5" />
      </div>
      <div className="min-w-0 flex-1">
        <div className="truncate text-sm font-medium text-foreground">{meta.title}</div>
        <div className="truncate text-xs text-muted-foreground">
          {_typeLabel(meta.content_type)}
          {subtitle ? ` · ${subtitle}` : ""}
        </div>
      </div>
    </button>
  );
}

export default ArtifactEntryCard;

"use client";

import { useCallback, useEffect, useState } from "react";
import { Download, FileText, X, FolderOpen } from "lucide-react";
import { Button } from "@/components/ui/button";
import { toast } from "sonner";
import {
  ApiRequestError,
  downloadChatArtifact,
  downloadSessionUpload,
  fetchArtifactContent,
  fetchSessionArtifacts,
  type ArtifactMeta,
  type SessionArtifactSummary,
  type SessionArtifactsResponse,
  type SessionUploadSummary,
} from "@/lib/api";
import { emitChatArtifactMetric } from "@/lib/chat-artifact-metrics";
import { getArtifactDisplayTypeLabel } from "@/lib/artifact-file-types";
import type { ArtifactPanelData } from "./ArtifactPanel";
import { ArtifactEntryCard } from "./ArtifactEntryCard";

type SessionFilesPanelProps = {
  sessionId: string;
  onClose: () => void;
  onOpenArtifact?: (data: ArtifactPanelData) => void;
};

function _summaryToMeta(s: SessionArtifactSummary): ArtifactMeta {
  return {
    artifact_id: s.artifact_id,
    title: s.title,
    content_type: s.content_type,
    current_version: s.current_version,
    editable: s.editable,
    source_type: s.source_type,
  };
}

function _formatBytes(n: number | null): string {
  if (n == null || Number.isNaN(n)) return "";
  if (n >= 1024 * 1024) return `${(n / (1024 * 1024)).toFixed(1)} MB`;
  if (n >= 1024) return `${(n / 1024).toFixed(1)} KB`;
  return `${n} B`;
}

function _formatCreatedDate(value?: string | null): string {
  if (!value) return "";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "";
  return new Intl.DateTimeFormat("zh-CN", {
    year: "numeric",
    month: "2-digit",
    day: "2-digit",
  }).format(date);
}

function _artifactSubtitle(artifact: SessionArtifactSummary): string {
  const parts: string[] = [];
  const created = _formatCreatedDate(artifact.created_at);
  if (created) parts.push(`创建于 ${created}`);
  parts.push(`v${artifact.current_version}`);
  const size = _formatBytes(artifact.size_bytes);
  if (size) parts.push(size);
  if (!artifact.previewable) parts.push("仅下载");
  return parts.join(" · ");
}

function _uploadSubtitle(upload: SessionUploadSummary): string {
  const parts: string[] = [];
  const created = _formatCreatedDate(upload.created_at);
  if (created) parts.push(`创建于 ${created}`);
  if (upload.content_type) parts.push(upload.content_type);
  const size = _formatBytes(upload.size_bytes);
  if (size) parts.push(size);
  return parts.join(" · ");
}

export function SessionFilesPanel({ sessionId, onClose, onOpenArtifact }: SessionFilesPanelProps) {
  const [data, setData] = useState<SessionArtifactsResponse | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    emitChatArtifactMetric({
      name: "session_files_panel_opened_total",
      session_id: sessionId,
    });
  }, [sessionId]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    fetchSessionArtifacts(sessionId)
      .then((r) => {
        if (!cancelled) setData(r);
      })
      .catch((err) => {
        if (cancelled) return;
        setError(err instanceof Error ? err.message : "加载文件失败");
      })
      .finally(() => {
        if (!cancelled) setLoading(false);
      });
    return () => {
      cancelled = true;
    };
  }, [sessionId]);

  const handleDownloadUpload = useCallback(
    async (upload: SessionUploadSummary) => {
      try {
        await downloadSessionUpload(sessionId, upload.file_id, upload.filename);
      } catch (err) {
        if (err instanceof ApiRequestError && (err.status === 403 || err.status === 404)) {
          toast.error("该文件无法下载或不存在");
        } else {
          toast.error(err instanceof Error ? err.message : "下载失败");
        }
      }
    },
    [sessionId],
  );

  // Open an artifact using the panel data *constructed by the card* (which picks
  // svg / code / html / markdown based on user intent). We only overlay fetched
  // text + current_version here.
  const handleOpenArtifact = useCallback(
    async (meta: ArtifactMeta, intended: ArtifactPanelData) => {
      if (!onOpenArtifact) return;
      try {
        const content = await fetchArtifactContent(meta.artifact_id);
        onOpenArtifact({
          ...intended,
          currentVersion: content.version_number,
          code: content.content_text,
        });
      } catch (err) {
        if (err instanceof ApiRequestError && err.status === 403) {
          toast.error("无权访问此 artifact");
        } else if (err instanceof ApiRequestError && err.status === 415) {
          toast.error("该 artifact 不支持预览，请直接下载");
        } else {
          toast.error(err instanceof Error ? err.message : "加载 artifact 失败");
        }
      }
    },
    [onOpenArtifact],
  );

  const handleDownloadArtifact = useCallback(
    async (artifact: SessionArtifactSummary) => {
      if (!artifact.download_run_id || !artifact.download_filename) {
        toast.error("该 artifact 暂不支持下载");
        return;
      }
      try {
        await downloadChatArtifact(
          artifact.download_run_id,
          artifact.download_filename,
          artifact.title || artifact.download_filename,
        );
      } catch (err) {
        if (err instanceof ApiRequestError && (err.status === 403 || err.status === 404)) {
          toast.error("该 artifact 无法下载或不存在");
        } else {
          toast.error(err instanceof Error ? err.message : "下载失败");
        }
      }
    },
    [],
  );

  return (
    <div className="flex h-full flex-col bg-card border-l border-border">
      <div className="flex items-center justify-between px-4 py-3 border-b border-border">
        <div className="flex items-center gap-2">
          <FolderOpen className="h-4 w-4 text-muted-foreground" />
          <h3 className="text-sm font-semibold">会话文件</h3>
        </div>
        <Button size="sm" variant="ghost" className="h-7 w-7 p-0" onClick={onClose} aria-label="关闭">
          <X className="h-4 w-4" />
        </Button>
      </div>

      <div className="flex-1 overflow-auto p-4 space-y-6">
        {loading && <p className="text-sm text-muted-foreground">加载中...</p>}
        {error && !loading && <p className="text-sm text-warning-fg">{error}</p>}

        {data && !loading && !error && (
          <>
            <section>
              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Artifacts
              </h4>
              {data.artifacts.length === 0 ? (
                <p className="text-sm text-muted-foreground">本对话暂无生成内容</p>
              ) : (
                <div className="space-y-2">
                  {data.artifacts.map((a) => (
                    <ArtifactEntryCard
                      key={a.artifact_id}
                      meta={_summaryToMeta(a)}
                      subtitle={_artifactSubtitle(a)}
                      typeLabel={getArtifactDisplayTypeLabel({
                        downloadFilename: a.download_filename,
                        title: a.title,
                        contentType: a.content_type,
                        previewable: a.previewable,
                      })}
                      previewable={a.previewable}
                      onOpen={a.previewable ? (intended) => handleOpenArtifact(_summaryToMeta(a), intended) : undefined}
                      onDownload={a.download_run_id && a.download_filename ? () => handleDownloadArtifact(a) : undefined}
                    />
                  ))}
                </div>
              )}
            </section>

            <section>
              <h4 className="mb-2 text-xs font-semibold uppercase tracking-wide text-muted-foreground">
                Content
              </h4>
              {data.uploads.length === 0 ? (
                <p className="text-sm text-muted-foreground">未上传文件</p>
              ) : (
                <div className="space-y-2">
                  {data.uploads.map((u: SessionUploadSummary) => (
                    <div
                      key={u.file_id}
                      className="flex items-center gap-3 rounded-lg border border-border bg-card px-3 py-2.5"
                    >
                      <div className="flex h-9 w-9 items-center justify-center rounded-md bg-muted text-muted-foreground">
                        <FileText className="h-5 w-5" />
                      </div>
                      <div className="min-w-0 flex-1">
                        <div className="truncate text-sm font-medium">{u.filename}</div>
                        <div className="truncate text-xs text-muted-foreground">{_uploadSubtitle(u)}</div>
                      </div>
                      <Button
                        size="sm"
                        variant="ghost"
                        className="h-7 w-7 p-0"
                        title="下载"
                        aria-label="下载"
                        onClick={() => handleDownloadUpload(u)}
                      >
                        <Download className="h-4 w-4" />
                      </Button>
                    </div>
                  ))}
                </div>
              )}
            </section>
          </>
        )}
      </div>
    </div>
  );
}

export default SessionFilesPanel;

"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ChevronDown, ChevronRight, Code2, Copy, Eye, Maximize2, AlertTriangle } from "lucide-react";
import type { MessageSegment } from "./parseArtifacts";
import { wrapHtmlArtifact } from "./wrapHtmlArtifact";
import { hasExternalResources } from "./detectExternalResources";
import { useArtifactMessaging } from "./useArtifactMessaging";
import type { ArtifactPanelData } from "./ArtifactPanel";
import type { ArtifactMeta } from "@/lib/api";
import { emitChatArtifactMetric } from "@/lib/chat-artifact-metrics";

type ArtifactCardProps = {
  segment: Extract<MessageSegment, { type: "artifact" }>;
  artifactId: string;
  isLatestAssistantMessage: boolean;
  onOpenPanel?: (data: ArtifactPanelData) => void;
  /** When false (kill switch), render as static code block instead of iframe */
  interactiveEnabled?: boolean;
  /** v5: persisted artifact meta — when present, overrides the temporary artifactId and
   *  enables versioned editing in ArtifactPanel. */
  meta?: ArtifactMeta | null;
};

const IFRAME_LOAD_TIMEOUT_MS = 10_000;

export default function ArtifactCard({
  segment,
  artifactId,
  isLatestAssistantMessage,
  onOpenPanel,
  interactiveEnabled = true,
  meta = null,
}: ArtifactCardProps) {
  const [isExpanded, setIsExpanded] = useState(isLatestAssistantMessage);
  const [renderError, setRenderError] = useState<string | null>(null);
  const iframeRef = useRef<HTMLIFrameElement>(null);
  const metricSentRef = useRef(false);

  // External resource detection — block interactive rendering if non-inline deps found
  const hasExternal = segment.artifactType === "html" && hasExternalResources(segment.content);
  const canRenderInteractive = segment.artifactType === "html" && interactiveEnabled && !hasExternal;

  // Artifact messaging (height sync + slide state)
  const { height } = useArtifactMessaging(iframeRef, 520);

  // Auto-collapse when this is no longer the latest assistant message
  useEffect(() => {
    if (!isLatestAssistantMessage) {
      setIsExpanded(false);
    }
  }, [isLatestAssistantMessage]);

  useEffect(() => {
    if (metricSentRef.current) return;
    metricSentRef.current = true;
    emitChatArtifactMetric({
      name: "ai_artifact_ui_rendered_total",
      tags: {
        source: meta?.source_type ?? (artifactId.startsWith("live-") ? "live" : "unknown"),
        content_type: segment.artifactType,
      },
    });
  }, [artifactId, meta?.source_type, segment.artifactType]);

  // iframe load timeout — use callback ref pattern to avoid race with sandbox iframes
  // (contentDocument is inaccessible with sandbox="allow-scripts" without allow-same-origin)
  const iframeLoadedRef = useRef(false);
  const timeoutRef = useRef<ReturnType<typeof setTimeout>>();

  const handleIframeLoad = useCallback(() => {
    iframeLoadedRef.current = true;
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
  }, []);

  useEffect(() => {
    if (!isExpanded || !canRenderInteractive || renderError) return;
    if (iframeLoadedRef.current) return;

    timeoutRef.current = setTimeout(() => {
      if (!iframeLoadedRef.current) setRenderError("渲染超时");
    }, IFRAME_LOAD_TIMEOUT_MS);

    return () => {
      if (timeoutRef.current) clearTimeout(timeoutRef.current);
    };
  }, [isExpanded, canRenderInteractive, renderError]);

  function handleCopy() {
    navigator.clipboard.writeText(segment.content).catch(() => {});
  }

  function handleOpenPanel() {
    const isHtml = segment.artifactType === "html";
    const isMarkdown = segment.artifactType === "markdown";
    const isText = segment.artifactType === "text";
    const panelType: "html" | "markdown" | "text" | "code" =
      isHtml ? "html" : isMarkdown ? "markdown" : isText ? "text" : "code";
    onOpenPanel?.({
      id: meta?.artifact_id || artifactId,
      artifactId: meta?.artifact_id || artifactId,
      currentVersion: meta?.current_version,
      editable: meta?.editable ?? false,
      type: panelType,
      code: segment.content,
      language: segment.artifactType,
      title: segment.title || meta?.title || "Artifact",
      interactive: isHtml && interactiveEnabled && !hasExternal,
    });
  }

  const isEmpty = !segment.content.trim();

  return (
    <div className="my-3 rounded-[12px] border border-border bg-white overflow-hidden shadow-sm">
      {/* Header */}
      <div
        className="flex items-center justify-between px-3 py-2 bg-secondary border-b border-border cursor-pointer select-none"
        onClick={() => setIsExpanded(!isExpanded)}
      >
        <div className="flex items-center gap-2 text-sm font-medium text-foreground">
          {isExpanded ? (
            <ChevronDown className="h-4 w-4 text-muted-foreground" />
          ) : (
            <ChevronRight className="h-4 w-4 text-muted-foreground" />
          )}
          <Code2 className="h-4 w-4 text-muted-foreground" />
          <span className="truncate max-w-[200px]">{segment.title || "Artifact"}</span>
          <Badge variant="secondary" className="text-[10px] px-1.5 py-0">
            {segment.artifactType.toUpperCase()}
          </Badge>
        </div>
        {isExpanded && (
          <div className="flex items-center gap-1">
            <Button
              size="sm"
              variant="ghost"
              className="h-6 w-6 p-0"
              onClick={(e) => { e.stopPropagation(); handleCopy(); }}
              aria-label="复制代码"
              title="复制代码"
            >
              <Copy className="h-3 w-3" />
            </Button>
            {onOpenPanel && (
              <Button
                size="sm"
                variant="ghost"
                className="h-6 w-6 p-0"
                onClick={(e) => { e.stopPropagation(); handleOpenPanel(); }}
                aria-label="在面板中打开"
                title="在面板中打开"
              >
                <Maximize2 className="h-3 w-3" />
              </Button>
            )}
          </div>
        )}
      </div>

      {/* Content */}
      {isExpanded && (
        <div className="relative">
          {isEmpty ? (
            <div className="p-4 text-sm text-muted-foreground text-center">生成内容为空</div>
          ) : renderError ? (
            <div className="p-4 space-y-2">
              <p className="text-sm text-warning-fg">{renderError}</p>
              <pre className="text-xs bg-secondary p-3 rounded-md overflow-auto max-h-[300px] whitespace-pre-wrap font-mono">
                {segment.content}
              </pre>
            </div>
          ) : hasExternal ? (
            <div className="p-4 space-y-2">
              <div className="flex items-center gap-2 text-sm text-warning-fg">
                <AlertTriangle className="h-4 w-4 flex-shrink-0" />
                <span>此内容引用了外部资源，无法交互预览</span>
              </div>
              <pre className="text-xs bg-secondary p-3 rounded-md overflow-auto max-h-[400px] whitespace-pre-wrap font-mono">
                {segment.content}
              </pre>
            </div>
          ) : canRenderInteractive ? (
            <iframe
              ref={iframeRef}
              srcDoc={wrapHtmlArtifact(segment.content)}
              sandbox="allow-scripts"
              className="w-full border-0"
              style={{ height: `${height}px` }}
              title={segment.title || "Artifact Preview"}
              onLoad={handleIframeLoad}
            />
          ) : (
            <pre className="text-xs bg-secondary p-3 rounded-md overflow-auto max-h-[400px] whitespace-pre-wrap font-mono">
              {segment.content}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

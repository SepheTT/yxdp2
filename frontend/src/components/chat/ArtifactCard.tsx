"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { ChevronDown, ChevronRight, Code2, Copy, Eye, Maximize2 } from "lucide-react";
import type { MessageSegment } from "./parseArtifacts";
import { wrapHtmlArtifact } from "./wrapHtmlArtifact";
import type { ArtifactPanelData } from "./ArtifactPanel";

type ArtifactCardProps = {
  segment: Extract<MessageSegment, { type: "artifact" }>;
  artifactId: string;
  isLatestAssistantMessage: boolean;
  onOpenPanel?: (data: ArtifactPanelData) => void;
  /** When false (kill switch), render as static code block instead of iframe */
  interactiveEnabled?: boolean;
};

const IFRAME_LOAD_TIMEOUT_MS = 10_000;

export default function ArtifactCard({
  segment,
  artifactId,
  isLatestAssistantMessage,
  onOpenPanel,
  interactiveEnabled = true,
}: ArtifactCardProps) {
  const [isExpanded, setIsExpanded] = useState(isLatestAssistantMessage);
  const [renderError, setRenderError] = useState<string | null>(null);
  const iframeRef = useRef<HTMLIFrameElement>(null);

  // Auto-collapse when this is no longer the latest assistant message
  useEffect(() => {
    if (!isLatestAssistantMessage) {
      setIsExpanded(false);
    }
  }, [isLatestAssistantMessage]);

  // iframe load timeout — use callback ref pattern to avoid race with sandbox iframes
  // (contentDocument is inaccessible with sandbox="allow-scripts" without allow-same-origin)
  const iframeLoadedRef = useRef(false);
  const timeoutRef = useRef<ReturnType<typeof setTimeout>>();

  const handleIframeLoad = useCallback(() => {
    iframeLoadedRef.current = true;
    if (timeoutRef.current) clearTimeout(timeoutRef.current);
  }, []);

  useEffect(() => {
    // Don't reset iframeLoadedRef here — onLoad may have already fired
    // before this effect runs (srcDoc iframes can load almost instantly)
    if (!isExpanded || segment.artifactType !== "html" || !interactiveEnabled || renderError) return;
    if (iframeLoadedRef.current) return; // already loaded, skip timeout

    timeoutRef.current = setTimeout(() => {
      if (!iframeLoadedRef.current) setRenderError("渲染超时");
    }, IFRAME_LOAD_TIMEOUT_MS);

    return () => {
      if (timeoutRef.current) clearTimeout(timeoutRef.current);
    };
  }, [isExpanded, segment.artifactType, renderError]);

  function handleCopy() {
    navigator.clipboard.writeText(segment.content).catch(() => {});
  }

  function handleOpenPanel() {
    const isHtml = segment.artifactType === "html";
    onOpenPanel?.({
      id: artifactId,
      type: isHtml ? "html" : "code",
      code: segment.content,
      language: segment.artifactType,
      title: segment.title || "Artifact",
      interactive: isHtml && interactiveEnabled,
    });
  }

  const isEmpty = !segment.content.trim();

  return (
    <div className="my-3 rounded-lg border border-border bg-card overflow-hidden shadow-sm">
      {/* Header */}
      <div
        className="flex items-center justify-between px-3 py-2 bg-muted border-b border-border cursor-pointer select-none"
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
              <pre className="text-xs bg-muted p-3 rounded overflow-auto max-h-[300px] whitespace-pre-wrap font-mono">
                {segment.content}
              </pre>
            </div>
          ) : segment.artifactType === "html" && interactiveEnabled ? (
            <iframe
              ref={iframeRef}
              srcDoc={wrapHtmlArtifact(segment.content)}
              sandbox="allow-scripts"
              className="w-full border-0"
              style={{ height: "400px" }}
              title={segment.title || "Artifact Preview"}
              onLoad={handleIframeLoad}
            />
          ) : (
            <pre className="text-xs bg-muted p-3 overflow-auto max-h-[400px] whitespace-pre-wrap font-mono">
              {segment.content}
            </pre>
          )}
        </div>
      )}
    </div>
  );
}

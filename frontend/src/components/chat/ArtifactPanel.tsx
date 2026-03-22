"use client";

import { useCallback, useEffect, useRef, useState } from "react";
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
import { wrapHtmlArtifact } from "./wrapHtmlArtifact";
import { useArtifactMessaging } from "./useArtifactMessaging";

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
};

type ArtifactPanelProps = {
  data: ArtifactPanelData;
  onClose: () => void;
};

export function ArtifactPanel({ data, onClose }: ArtifactPanelProps) {
  const [copied, setCopied] = useState(false);
  const [isEditing, setIsEditing] = useState(false);
  const [editedCode, setEditedCode] = useState(data.code);
  const panelIframeRef = useRef<HTMLIFrameElement>(null);
  const { height: panelHeight } = useArtifactMessaging(panelIframeRef, 520);

  // Reset when data changes
  useEffect(() => {
    setEditedCode(data.code);
    setIsEditing(false);
  }, [data.id, data.code]);

  const isTruncated = editedCode.length > PANEL_MAX_CHARS;
  const displayCode = isTruncated ? editedCode.slice(0, PANEL_MAX_CHARS) : editedCode;

  const handleCopy = useCallback(async () => {
    await navigator.clipboard.writeText(editedCode);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }, [editedCode]);

  // Raw format download
  const handleDownloadRaw = useCallback(() => {
    const extMap: Record<string, string> = { html: "html", markdown: "md" };
    const ext = extMap[data.type] || data.language || "txt";
    const filename = data.title
      ? `${data.title}.${ext}`
      : `artifact.${ext}`;
    const blob = new Blob([editedCode], { type: "text/plain" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  }, [data, editedCode]);

  // Word (.doc) export — HTML with Office XML namespaces
  const handleDownloadWord = useCallback(() => {
    const fullHtml = `<html xmlns:o="urn:schemas-microsoft-com:office:office"
      xmlns:w="urn:schemas-microsoft-com:office:word"
      xmlns="http://www.w3.org/TR/REC-html40">
      <head><meta charset="utf-8">
      <style>body { font-family: 仿宋, FangSong, serif; }</style>
      </head><body>${editedCode}</body></html>`;
    const blob = new Blob(["\ufeff" + fullHtml], { type: "application/msword" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = `${data.title || "artifact"}.doc`;
    a.click();
    URL.revokeObjectURL(url);
  }, [data.title, editedCode]);

  // PDF export — sandboxed iframe + print()
  const handleDownloadPDF = useCallback(() => {
    const htmlDoc = `<!DOCTYPE html><html><head>
      <meta charset="utf-8">
      <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:;">
      <title>${data.title || "Artifact"}</title>
      <style>
        body { font-family: 仿宋, FangSong, serif; font-size: 16px; line-height: 2;
               max-width: 794px; margin: 0 auto; padding: 40px; }
        @media print { body { padding: 0; } }
      </style>
      </head><body>${editedCode}</body></html>`;

    const iframe = document.createElement("iframe");
    iframe.style.position = "fixed";
    iframe.style.left = "-9999px";
    iframe.style.width = "794px";
    iframe.style.height = "1123px";
    // allow-same-origin: enables contentWindow.print()
    // allow-modals: allows print() to show dialog
    // No allow-scripts: blocks <script> and event handlers in content
    iframe.setAttribute("sandbox", "allow-same-origin allow-modals");
    iframe.srcdoc = htmlDoc;

    iframe.onload = () => {
      const cleanup = () => {
        if (iframe.parentNode) iframe.parentNode.removeChild(iframe);
      };
      // Clean up after print dialog closes
      iframe.contentWindow?.addEventListener("afterprint", cleanup);
      // Fallback: force cleanup after 60s
      setTimeout(cleanup, 60_000);
      iframe.contentWindow?.print();
    };

    document.body.appendChild(iframe);
  }, [data.title, editedCode]);

  const rawExt = data.type === "html" ? "html" : data.type === "markdown" ? "md" : (data.language || "txt");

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
            tooltip={copied ? "已复制" : "复制"}
            icon={copied ? CheckIcon : Copy}
            onClick={handleCopy}
          />
          {data.type === "html" ? (
            data.interactive ? (
              /* Interactive artifacts: only raw HTML download (Word/PDF won't work with JS) */
              <Button className="h-8 w-8 p-0 text-muted-foreground hover:text-foreground" size="sm" variant="ghost" onClick={handleDownloadRaw} title="下载 HTML">
                <Download className="h-4 w-4" />
              </Button>
            ) : (
            <DropdownMenu>
              <DropdownMenuTrigger asChild>
                <Button className="h-8 w-8 p-0 text-muted-foreground hover:text-foreground" size="sm" variant="ghost">
                  <Download className="h-4 w-4" />
                </Button>
              </DropdownMenuTrigger>
              <DropdownMenuContent align="end">
                <DropdownMenuItem onClick={handleDownloadRaw}>
                  原格式 (.{rawExt})
                </DropdownMenuItem>
                <DropdownMenuItem onClick={handleDownloadWord}>
                  Word (.doc)
                </DropdownMenuItem>
                <DropdownMenuItem onClick={handleDownloadPDF}>
                  PDF（打印）
                </DropdownMenuItem>
              </DropdownMenuContent>
            </DropdownMenu>
            )
          ) : (
            <ArtifactAction tooltip="下载" icon={Download} onClick={handleDownloadRaw} />
          )}
          <ArtifactClose onClick={onClose} />
        </ArtifactActions>
      </ArtifactHeader>
      <ArtifactContent className="p-0">
        {isEditing ? (
          <textarea
            value={editedCode}
            onChange={(e) => setEditedCode(e.target.value)}
            className="w-full h-full min-h-[400px] p-4 font-mono text-sm resize-none border-0 focus:outline-none bg-card"
          />
        ) : data.type === "html" ? (
          <iframe
            ref={panelIframeRef}
            srcDoc={data.interactive
              ? wrapHtmlArtifact(displayCode)
              : `<!DOCTYPE html><html><head><meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline';"></head><body>${displayCode}</body></html>`
            }
            className="w-full border-0 bg-card"
            style={{ minHeight: "400px", height: data.interactive ? `${panelHeight}px` : undefined }}
            sandbox={data.interactive ? "allow-scripts" : ""}
            title={data.interactive ? "Artifact Preview" : "HTML Preview"}
          />
        ) : data.type === "markdown" ? (
          <div className="p-4 overflow-auto h-full">
            <MarkdownRenderer content={displayCode} />
          </div>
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

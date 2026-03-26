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
import { ApiRequestError, downloadChatArtifact, fetchChatArtifactText } from "@/lib/api";

/** Max chars rendered in panel; beyond this we truncate */
const PANEL_MAX_CHARS = 200_000;

/** Lightweight Markdown → HTML conversion for Word/PDF export.
 *  Covers: headings, tables, bold, italic, lists, horizontal rules, paragraphs.
 *  Not a full parser — just enough for structured reports. */
function markdownToHtml(md: string): string {
  let html = md
    // Headings
    .replace(/^######\s+(.+)$/gm, "<h6>$1</h6>")
    .replace(/^#####\s+(.+)$/gm, "<h5>$1</h5>")
    .replace(/^####\s+(.+)$/gm, "<h4>$1</h4>")
    .replace(/^###\s+(.+)$/gm, "<h3>$1</h3>")
    .replace(/^##\s+(.+)$/gm, "<h2>$1</h2>")
    .replace(/^#\s+(.+)$/gm, "<h1>$1</h1>")
    // Bold & italic
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\*(.+?)\*/g, "<em>$1</em>")
    // Horizontal rules
    .replace(/^---+$/gm, "<hr>")
    // Unordered lists
    .replace(/^[-*]\s+(.+)$/gm, "<li>$1</li>")
    // Ordered lists
    .replace(/^\d+\.\s+(.+)$/gm, "<li>$1</li>");

  // Wrap consecutive <li> in <ul>
  html = html.replace(/((?:<li>.*<\/li>\n?)+)/g, "<ul>$1</ul>");

  // Tables: detect lines with |
  const lines = html.split("\n");
  const out: string[] = [];
  let inTable = false;
  for (const line of lines) {
    const trimmed = line.trim();
    if (trimmed.startsWith("|") && trimmed.endsWith("|")) {
      // Skip separator rows like |------|------|
      if (/^\|[\s-:|]+\|$/.test(trimmed)) continue;
      const cells = trimmed.slice(1, -1).split("|").map((c) => c.trim());
      if (!inTable) {
        out.push("<table border='1' cellpadding='4' cellspacing='0' style='border-collapse:collapse;width:100%'>");
        out.push("<tr>" + cells.map((c) => `<th>${c}</th>`).join("") + "</tr>");
        inTable = true;
      } else {
        out.push("<tr>" + cells.map((c) => `<td>${c}</td>`).join("") + "</tr>");
      }
    } else {
      if (inTable) {
        out.push("</table>");
        inTable = false;
      }
      // Wrap plain text lines in <p> (skip empty lines and already-tagged lines)
      if (trimmed && !trimmed.startsWith("<")) {
        out.push(`<p>${trimmed}</p>`);
      } else {
        out.push(line);
      }
    }
  }
  if (inTable) out.push("</table>");
  return out.join("\n");
}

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
  const [editedCode, setEditedCode] = useState(data.code);
  const [isStoredLoading, setIsStoredLoading] = useState(false);
  const [storedLoadError, setStoredLoadError] = useState<string | null>(null);
  const [storedRetryToken, setStoredRetryToken] = useState(0);
  const panelIframeRef = useRef<HTMLIFrameElement>(null);
  const { height: panelHeight } = useArtifactMessaging(panelIframeRef, 520);

  // Reset when data changes
  useEffect(() => {
    setEditedCode(data.code);
    setIsEditing(false);
    setStoredLoadError(null);
    setStoredRetryToken(0);
  }, [data.id, data.code]);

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
        setEditedCode(html);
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

  const isTruncated = editedCode.length > PANEL_MAX_CHARS;
  const displayCode = isTruncated ? editedCode.slice(0, PANEL_MAX_CHARS) : editedCode;
  const canCopy = editedCode.length > 0;

  const handleCopy = useCallback(async () => {
    if (!editedCode) return;
    await navigator.clipboard.writeText(editedCode);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }, [editedCode]);

  // Raw format download
  const handleDownloadRaw = useCallback(async () => {
    const extMap: Record<string, string> = { html: "html", markdown: "md" };
    const ext = extMap[data.type] || data.language || "txt";
    const filename = data.title
      ? `${data.title}.${ext}`
      : `artifact.${ext}`;
    if (data.storedArtifact && !isEditing) {
      await downloadChatArtifact(
        data.storedArtifact.runId,
        data.storedArtifact.filename,
        filename,
      );
      return;
    }
    const blob = new Blob([editedCode], { type: "text/plain" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename;
    a.click();
    URL.revokeObjectURL(url);
  }, [data, editedCode, isEditing]);

  // Word (.doc) export — HTML with Office XML namespaces
  const handleDownloadWord = useCallback(() => {
    const bodyHtml = data.type === "markdown" ? markdownToHtml(editedCode) : editedCode;
    const fullHtml = `<html xmlns:o="urn:schemas-microsoft-com:office:office"
      xmlns:w="urn:schemas-microsoft-com:office:word"
      xmlns="http://www.w3.org/TR/REC-html40">
      <head><meta charset="utf-8">
      <style>body { font-family: 仿宋, FangSong, serif; }</style>
      </head><body>${bodyHtml}</body></html>`;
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
    const bodyHtml = data.type === "markdown" ? markdownToHtml(editedCode) : editedCode;
    const htmlDoc = `<!DOCTYPE html><html><head>
      <meta charset="utf-8">
      <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:;">
      <title>${data.title || "Artifact"}</title>
      <style>
        body { font-family: 仿宋, FangSong, serif; font-size: 16px; line-height: 2;
               max-width: 794px; margin: 0 auto; padding: 40px; }
        table { border-collapse: collapse; width: 100%; margin: 8px 0; }
        th, td { border: 1px solid #333; padding: 4px 8px; text-align: left; font-size: 14px; }
        th { background: #f0f0f0; }
        @media print { body { padding: 0; } }
      </style>
      </head><body>${bodyHtml}</body></html>`;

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
          ) : (
            <ArtifactAction tooltip="下载" icon={Download} onClick={handleDownloadRaw} />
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
        ) : isEditing ? (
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
            className="w-full border-0 bg-card flex-1"
            style={{ minHeight: "400px", height: data.interactive ? `${panelHeight}px` : "100%" }}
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

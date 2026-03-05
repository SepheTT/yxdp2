"use client";

import { useCallback, useEffect, useState } from "react";
import {
  Artifact,
  ArtifactHeader,
  ArtifactTitle,
  ArtifactActions,
  ArtifactAction,
  ArtifactClose,
  ArtifactContent,
} from "@/components/ai-elements/artifact";
import { Copy, Download, CheckIcon, Pencil, Eye } from "lucide-react";
import { CodeArtifact } from "./CodeArtifact";
import { MarkdownRenderer } from "./MarkdownRenderer";

/** Max chars rendered in panel; beyond this we truncate */
const PANEL_MAX_CHARS = 200_000;

export type ArtifactPanelData = {
  id: string;
  type: "code" | "html" | "markdown";
  code: string;
  language: string;
  title?: string;
  truncated?: boolean;
};

type ArtifactPanelProps = {
  data: ArtifactPanelData;
  onClose: () => void;
};

export function ArtifactPanel({ data, onClose }: ArtifactPanelProps) {
  const [copied, setCopied] = useState(false);
  const [isEditing, setIsEditing] = useState(false);
  const [editedCode, setEditedCode] = useState(data.code);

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

  const handleDownload = useCallback(() => {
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

  return (
    <Artifact>
      <ArtifactHeader>
        <div className="min-w-0">
          <ArtifactTitle className="truncate">
            {data.title || `${data.language} 代码`}
          </ArtifactTitle>
          {isTruncated && (
            <p className="text-xs text-amber-600 mt-0.5">已截断显示（{(PANEL_MAX_CHARS / 1000).toFixed(0)}K 字符上限）</p>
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
          <ArtifactAction tooltip="下载" icon={Download} onClick={handleDownload} />
          <ArtifactClose onClick={onClose} />
        </ArtifactActions>
      </ArtifactHeader>
      <ArtifactContent className="p-0">
        {isEditing ? (
          <textarea
            value={editedCode}
            onChange={(e) => setEditedCode(e.target.value)}
            className="w-full h-full min-h-[400px] p-4 font-mono text-sm resize-none border-0 focus:outline-none bg-white"
          />
        ) : data.type === "html" ? (
          <iframe
            srcDoc={`<!DOCTYPE html>
<html>
<head>
<meta http-equiv="Content-Security-Policy" content="default-src 'none'; img-src data:; style-src 'unsafe-inline';">
</head>
<body>${displayCode}</body>
</html>`}
            className="w-full h-full min-h-[400px] border-0 bg-white"
            sandbox=""
            title="HTML Preview"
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

"use client";

import { useCallback, useState } from "react";
import {
  Artifact,
  ArtifactHeader,
  ArtifactTitle,
  ArtifactActions,
  ArtifactAction,
  ArtifactClose,
  ArtifactContent,
} from "@/components/ai-elements/artifact";
import { Copy, Download, CheckIcon } from "lucide-react";
import { CodeArtifact } from "./CodeArtifact";

/** Max chars rendered in panel; beyond this we truncate */
const PANEL_MAX_CHARS = 200_000;

export type ArtifactPanelData = {
  id: string;
  type: "code" | "html";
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
  const isTruncated = data.code.length > PANEL_MAX_CHARS;
  const displayCode = isTruncated ? data.code.slice(0, PANEL_MAX_CHARS) : data.code;

  const handleCopy = useCallback(async () => {
    await navigator.clipboard.writeText(displayCode);
    setCopied(true);
    setTimeout(() => setCopied(false), 2000);
  }, [displayCode]);

  const handleDownload = useCallback(() => {
    const ext = data.language === "html" ? "html" : data.language || "txt";
    const filename = data.title
      ? `${data.title}.${ext}`
      : `artifact.${ext}`;
    const suffix = isTruncated ? "-truncated" : "";
    const blob = new Blob([displayCode], { type: "text/plain" });
    const url = URL.createObjectURL(blob);
    const a = document.createElement("a");
    a.href = url;
    a.download = filename.replace(`.${ext}`, `${suffix}.${ext}`);
    a.click();
    URL.revokeObjectURL(url);
  }, [data, displayCode, isTruncated]);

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
            tooltip={copied ? "已复制" : "复制"}
            icon={copied ? CheckIcon : Copy}
            onClick={handleCopy}
          />
          <ArtifactAction tooltip="下载" icon={Download} onClick={handleDownload} />
          <ArtifactClose onClick={onClose} />
        </ArtifactActions>
      </ArtifactHeader>
      <ArtifactContent className="p-0">
        {data.type === "code" ? (
          <CodeArtifact
            code={displayCode}
            language={data.language}
            title={data.title}
          />
        ) : (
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
        )}
      </ArtifactContent>
    </Artifact>
  );
}

"use client";

import { useCallback, useMemo, useState } from "react";
import {
  CodeBlock,
  CodeBlockHeader,
  CodeBlockTitle,
  CodeBlockFilename,
  CodeBlockActions,
  CodeBlockCopyButton,
} from "@/components/ai-elements/code-block";
import { CheckIcon, CopyIcon, Maximize2 } from "lucide-react";
import { Button } from "@/components/ui/button";
import type { ArtifactPanelData } from "./ArtifactPanel";

/** Performance threshold: skip Shiki for very large inline code blocks */
const INLINE_HIGHLIGHT_MAX_CHARS = 20_000;
/** Skip Shiki highlighting for code blocks exceeding this many lines */
const HIGHLIGHT_LINE_LIMIT = 500;

type CodeArtifactProps = {
  code: string;
  language?: string;
  title?: string;
  showOpenInPanel?: boolean;
  onOpenInPanel?: (data: ArtifactPanelData) => void;
  /** Override max chars for inline highlighting */
  maxInlineChars?: number;
};

export function CodeArtifact({
  code,
  language = "text",
  title,
  showOpenInPanel = false,
  onOpenInPanel,
  maxInlineChars = INLINE_HIGHLIGHT_MAX_CHARS,
}: CodeArtifactProps) {
  const isTruncated = code.length > maxInlineChars;
  const displayCode = isTruncated ? code.slice(0, maxInlineChars) : code;

  // Panel always gets the FULL code (up to ArtifactPanel's own PANEL_MAX_CHARS limit)
  const panelData = useMemo(
    (): ArtifactPanelData => ({
      id: `${language}-${code.length}-${code.slice(0, 32)}`,
      type: language === "html" ? "html" : "code",
      code,
      language,
      title,
      truncated: false,
    }),
    [code, language, title]
  );

  const handleOpen = useCallback(() => {
    onOpenInPanel?.(panelData);
  }, [onOpenInPanel, panelData]);

  // For very large code (500+ lines): skip Shiki, render plain text
  const lineCount = displayCode.split("\n").length;
  const skipHighlight = lineCount > HIGHLIGHT_LINE_LIMIT;

  // For very large code: plain pre without Shiki (avoids main-thread blocking)
  if ((isTruncated && !showOpenInPanel) || skipHighlight) {
    return (
      <PlainCodeBlock
        code={code}
        displayCode={displayCode}
        language={language}
        title={title}
        isTruncated={isTruncated}
        showOpenInPanel={showOpenInPanel}
        onOpenInPanel={onOpenInPanel}
        onOpen={handleOpen}
      />
    );
  }

  return (
    <CodeBlock code={displayCode} language={language}>
      <CodeBlockHeader>
        <CodeBlockTitle>
          <CodeBlockFilename>{title || language}</CodeBlockFilename>
          {isTruncated && (
            <span className="ml-2 text-xs text-amber-600 font-normal">
              (已截断，点击展开查看完整内容)
            </span>
          )}
        </CodeBlockTitle>
        <CodeBlockActions>
          {showOpenInPanel && onOpenInPanel && (
            <button
              onClick={handleOpen}
              className="inline-flex items-center justify-center h-7 w-7 rounded-md text-zinc-400 hover:text-zinc-700 hover:bg-zinc-100 transition-colors"
              title="在面板中打开"
            >
              <Maximize2 className="h-3.5 w-3.5" />
            </button>
          )}
          <CodeBlockCopyButton />
        </CodeBlockActions>
      </CodeBlockHeader>
    </CodeBlock>
  );
}

/** Plain-text fallback for large/truncated code blocks — includes copy button */
function PlainCodeBlock({
  code,
  displayCode,
  language,
  title,
  isTruncated,
  showOpenInPanel,
  onOpenInPanel,
  onOpen,
}: {
  code: string;
  displayCode: string;
  language: string;
  title?: string;
  isTruncated: boolean;
  showOpenInPanel: boolean;
  onOpenInPanel?: (data: ArtifactPanelData) => void;
  onOpen: () => void;
}) {
  const [copied, setCopied] = useState(false);

  const handleCopy = useCallback(async () => {
    try {
      await navigator.clipboard.writeText(code);
      setCopied(true);
      setTimeout(() => setCopied(false), 2000);
    } catch { /* ignore */ }
  }, [code]);

  const Icon = copied ? CheckIcon : CopyIcon;

  return (
    <div
      className="relative w-full overflow-hidden rounded-xl border border-zinc-200 bg-white"
      style={{ contentVisibility: "auto", containIntrinsicSize: "auto 200px" }}
    >
      <div className="flex items-center justify-between border-b border-zinc-200 bg-zinc-50 px-3 py-2 text-xs text-zinc-500">
        <span className="font-mono">{title || language}</span>
        <div className="-my-1 -mr-1 flex items-center gap-1">
          {showOpenInPanel && onOpenInPanel && (
            <button
              onClick={onOpen}
              className="inline-flex items-center justify-center h-7 w-7 rounded-md text-zinc-400 hover:text-zinc-700 hover:bg-zinc-100 transition-colors"
              title="在面板中打开"
            >
              <Maximize2 className="h-3.5 w-3.5" />
            </button>
          )}
          <Button
            className="shrink-0 h-7 w-7 p-0 text-zinc-400 hover:text-zinc-700"
            onClick={handleCopy}
            size="icon"
            variant="ghost"
            title="复制"
          >
            <Icon size={14} />
          </Button>
        </div>
      </div>
      <pre className="m-0 p-4 text-sm font-mono text-zinc-800 overflow-auto max-h-[300px] border-0 bg-transparent">
        {displayCode}
        {isTruncated && "\n\n... (内容过长，已截断)"}
      </pre>
    </div>
  );
}

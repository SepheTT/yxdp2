"use client";

import React from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { remarkChineseMarkdownBold } from "@/lib/chinese-markdown-bold";
import { remarkPlainLatex } from "@/lib/plain-latex";
import { CodeArtifact } from "./CodeArtifact";
import type { ArtifactPanelData } from "./ArtifactPanel";
import { sourceCitationPlugin } from "./SourceQaSources";

type MarkdownRendererProps = {
  content: string;
  /** Show "Open in panel" button on code blocks (only in pages with artifact panel) */
  enableArtifactPanel?: boolean;
  /** Callback when user clicks "Open in panel" */
  onOpenArtifact?: (data: ArtifactPanelData) => void;
  className?: string;
  citationIds?: string[];
  onCitationClick?: (id: string) => void;
};

export function MarkdownRenderer({
  content,
  enableArtifactPanel = false,
  onOpenArtifact,
  className = "prose prose-sm max-w-none",
  citationIds,
  onCitationClick,
}: MarkdownRendererProps) {
  return (
    <div className={className}>
      <ReactMarkdown
        // Single tildes are literal range separators; only ~~text~~ is deletion.
        remarkPlugins={[[remarkGfm, { singleTilde: false }], remarkChineseMarkdownBold, remarkPlainLatex, ...(citationIds && onCitationClick ? [sourceCitationPlugin(new Set(citationIds))] : [])]}
        components={{
          button: ({ node, children }) => {
            const id = node?.properties?.["data-source-id"] || node?.properties?.dataSourceId;
            return <button type="button" className="mx-0.5 text-primary underline underline-offset-2" aria-label={`查看来源${id}`} onClick={() => onCitationClick?.(String(id))}>{children}</button>;
          },
          // Fenced code blocks are always <pre><code>. We intercept <pre>
          // to render CodeArtifact, which reliably distinguishes block vs inline.
          pre({ children }) {
            // Extract the <code> child rendered by ReactMarkdown
            const codeChild = React.Children.toArray(children).find(
              (child): child is React.ReactElement =>
                React.isValidElement(child) && (child as React.ReactElement).type === "code"
            );
            if (!codeChild) return <pre>{children}</pre>;

            const codeProps = codeChild.props as {
              className?: string;
              children?: React.ReactNode;
            };
            const raw = String(codeProps.children ?? "").replace(/\n$/, "");
            const match = /language-([\w-]+)/.exec(codeProps.className || "");
            const language = match?.[1] || "text";

            return (
              <CodeArtifact
                code={raw}
                language={language}
                showOpenInPanel={enableArtifactPanel}
                onOpenInPanel={onOpenArtifact}
              />
            );
          },
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}

"use client";

import React from "react";
import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import { CodeArtifact } from "./CodeArtifact";
import type { ArtifactPanelData } from "./ArtifactPanel";

type MarkdownRendererProps = {
  content: string;
  /** Show "Open in panel" button on code blocks (only in pages with artifact panel) */
  enableArtifactPanel?: boolean;
  /** Callback when user clicks "Open in panel" */
  onOpenArtifact?: (data: ArtifactPanelData) => void;
  className?: string;
};

export function MarkdownRenderer({
  content,
  enableArtifactPanel = false,
  onOpenArtifact,
  className = "prose prose-sm max-w-none",
}: MarkdownRendererProps) {
  return (
    <div className={className}>
      <ReactMarkdown
        // Single tildes are literal range separators; only ~~text~~ is deletion.
        remarkPlugins={[[remarkGfm, { singleTilde: false }]]}
        components={{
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

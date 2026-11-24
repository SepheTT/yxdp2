"use client";

import React from "react";
import ReactMarkdown, { type Components, type ExtraProps, type Options } from "react-markdown";
import { markdownRemarkPlugins } from "@/lib/markdown-utils";
import { CodeArtifact } from "./CodeArtifact";
import type { ArtifactPanelData } from "./ArtifactPanel";
import { sourceCitationPlugin } from "./SourceQaSources";

export type MarkdownRendererProps = {
  content: string;
  /** Show "Open in panel" button on code blocks (only in pages with artifact panel) */
  enableArtifactPanel?: boolean;
  /** Callback when user clicks "Open in panel" */
  onOpenArtifact?: (data: ArtifactPanelData) => void;
  className?: string;
  citationIds?: string[];
  onCitationClick?: (id: string) => void;
  /** Runs after the prose defaults and the optional built-in citation transform. */
  remarkPlugins?: Options["remarkPlugins"];
  /** Adds renderers for this surface. Built-in citation buttons and fenced code keep their behavior. */
  components?: Components;
};

const CitationButtonContext = React.createContext<
  Pick<MarkdownRendererProps, "citationIds" | "onCitationClick"> & { fallbackButton?: Components["button"] }
>({});

function CitationButton({ node, children, ...props }: React.ComponentProps<"button"> & ExtraProps) {
  const { citationIds, onCitationClick, fallbackButton: Button = "button" } = React.useContext(CitationButtonContext);
  const id = node?.properties?.["data-source-id"] || node?.properties?.dataSourceId;
  if (onCitationClick && citationIds?.includes(String(id))) {
    return <button type="button" className="mx-0.5 text-primary underline underline-offset-2" aria-label={`查看来源${id}`} onClick={() => onCitationClick(String(id))}>{children}</button>;
  }
  return <Button {...props} {...(typeof Button === "string" ? {} : { node })}>{children}</Button>;
}

export function MarkdownRenderer({
  content,
  enableArtifactPanel = false,
  onOpenArtifact,
  className = "prose prose-sm max-w-none",
  citationIds,
  onCitationClick,
  remarkPlugins,
  components,
}: MarkdownRendererProps) {
  const hasBuiltInCitations = Boolean(citationIds && onCitationClick);
  const Pre = components?.pre ?? "pre";
  const markdown = (
    <div className={className}>
      <ReactMarkdown
        // Single tildes are literal range separators; only ~~text~~ is deletion.
        remarkPlugins={[
          ...markdownRemarkPlugins({ recoverChineseBold: true }),
          ...(hasBuiltInCitations ? [sourceCitationPlugin(new Set(citationIds))] : []),
          ...(remarkPlugins ?? []),
        ]}
        components={{
          ...components,
          ...(hasBuiltInCitations ? { button: CitationButton } : {}),
          pre({ node, children, ...props }) {
            // Inspect the parsed node so a custom inline code renderer doesn't disable CodeArtifact.
            const code = node?.children.find(child => child.type === "element" && child.tagName === "code");
            if (code?.type !== "element") {
              return <Pre {...props} {...(typeof Pre === "string" ? {} : { node })}>{children}</Pre>;
            }
            const raw = code.children.map(child => child.type === "text" ? child.value : "").join("").replace(/\n$/, "");
            const match = /language-([\w-]+)/.exec(String(code.properties.className ?? ""));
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
  // Keep the component type stable while citation ids and callbacks change.
  return <CitationButtonContext.Provider value={{ citationIds, onCitationClick, fallbackButton: components?.button }}>
    {markdown}
  </CitationButtonContext.Provider>;
}

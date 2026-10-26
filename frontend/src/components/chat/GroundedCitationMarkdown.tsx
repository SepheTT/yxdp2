"use client";

import React, { useMemo } from "react";
import ReactMarkdown from "react-markdown";
import { remarkPlainLatex } from "@/lib/plain-latex";
import remarkGfm from "remark-gfm";
import { CodeArtifact } from "./CodeArtifact";
import {
  answerSourceSelections,
  type KnowledgeGrounding,
  type KnowledgeGroundingSource,
} from "@/lib/knowledge-grounding";

type CitationBinding = { number: number; source: KnowledgeGroundingSource };

const CITATION_RE = /依据\s*[:：]?\s*《([^》]{1,80})》(?:\s*第\s*(\d+)\s*页)?|\[(\d{1,2})\]/g;

function normalizedTitle(value: string): string {
  return value.normalize("NFKC").replace(/\s+/g, " ").trim();
}

function sourceBindings(grounding: KnowledgeGrounding | null | undefined) {
  return answerSourceSelections(grounding).flatMap((selection) => selection.sources);
}

function remarkGroundedCitations(
  sources: KnowledgeGroundingSource[],
  bindings: Map<string, CitationBinding>,
) {
  return () => (tree: any) => {
    bindings.clear();
    const numberByDocument = new Map<string, number>();
    for (const source of sources) {
      if (!numberByDocument.has(source.document_id)) {
        numberByDocument.set(source.document_id, numberByDocument.size + 1);
      }
    }

    const splitText = (node: any, parentType: string): any[] | null => {
      if (!node || typeof node !== "object") return null;
      if (node.type === "text" && !["link", "linkReference", "code", "inlineCode"].includes(parentType)) {
        const value = String(node.value || "");
        const children: any[] = [];
        let cursor = 0;
        for (const match of value.matchAll(CITATION_RE)) {
          const index = match.index ?? 0;
          const directNumber = match[3] ? Number(match[3]) : null;
          const title = normalizedTitle(match[1] || "");
          const page = match[2] ? Number(match[2]) : null;
          const matches = directNumber === null
            ? sources.filter((source) => (
                normalizedTitle(source.document_name) === title
                && (page === null || source.page_no === page)
              ))
            : sources[directNumber - 1]
              ? [sources[directNumber - 1]]
              : [];
          if (matches.length !== 1) continue;
          if (index > cursor) children.push({ type: "text", value: value.slice(cursor, index) });
          const source = matches[0];
          const number = directNumber ?? numberByDocument.get(source.document_id)!;
          const token = `pi-citation-${number}-${bindings.size}`;
          bindings.set(token, { number, source });
          children.push({
            type: "piGroundedCitation",
            data: {
              hName: "button",
              hProperties: {
                type: "button",
                "data-pi-citation-token": token,
              },
            },
            children: [{ type: "text", value: `[${number}]` }],
          });
          cursor = index + match[0].length;
        }
        if (children.length > 0) {
          if (cursor < value.length) children.push({ type: "text", value: value.slice(cursor) });
          return children;
        }
      }
      return null;
    };
    const visit = (node: any) => {
      if (!node || typeof node !== "object" || !Array.isArray(node.children)) return;
      for (let index = 0; index < node.children.length; index += 1) {
        const child = node.children[index];
        const replacement = splitText(child, node.type);
        if (replacement) {
          node.children.splice(index, 1, ...replacement);
          index += replacement.length - 1;
          continue;
        }
        visit(child);
      }
    };
    visit(tree);
  };
}

export function GroundedCitationMarkdown({
  content,
  grounding,
  onSelectSource,
  className = "prose prose-sm max-w-none overflow-x-hidden prose-table:w-full prose-table:table-fixed prose-th:break-words prose-td:break-words prose-pre:whitespace-pre-wrap prose-pre:break-words prose-code:break-words",
}: {
  content: string;
  grounding?: KnowledgeGrounding | null;
  onSelectSource?: (sourceRef: string) => void;
  className?: string;
}) {
  const sources = useMemo(() => sourceBindings(grounding), [grounding]);
  const bindings = useMemo(() => new Map<string, CitationBinding>(), [content, grounding]);
  const plugin = useMemo(() => remarkGroundedCitations(sources, bindings), [bindings, sources]);

  return (
    <div className={className}>
      <ReactMarkdown
        // Preserve literal ranges without changing the stored/cited content.
        remarkPlugins={[[remarkGfm, { singleTilde: false }], remarkPlainLatex, plugin]}
        components={{
          pre({ children }) {
            const codeChild = React.Children.toArray(children).find(
              (child): child is React.ReactElement => React.isValidElement(child) && child.type === "code",
            );
            if (!codeChild) return <pre>{children}</pre>;
            const props = codeChild.props as { className?: string; children?: React.ReactNode };
            const raw = String(props.children ?? "").replace(/\n$/, "");
            const language = /language-([\w-]+)/.exec(props.className || "")?.[1] || "text";
            return <CodeArtifact code={raw} language={language} showOpenInPanel={false} />;
          },
          button({ children, ...props }) {
            const tokenValue = (props as Record<string, unknown>)["data-pi-citation-token"];
            const token = typeof tokenValue === "string" ? tokenValue : "";
            const binding = token ? bindings.get(token) : undefined;
            if (!binding) return <button {...props}>{children}</button>;
            return (
              <button
                type="button"
                className="mx-0.5 inline-flex align-baseline font-medium text-primary underline decoration-primary/35 underline-offset-2 hover:decoration-primary focus-visible:rounded-sm focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                aria-label={`查看引用 ${binding.number}：${binding.source.document_name}`}
                data-testid="pi-inline-citation"
                onClick={() => onSelectSource?.(binding.source.source_ref)}
              >
                {children}
              </button>
            );
          },
        }}
      >
        {content}
      </ReactMarkdown>
    </div>
  );
}

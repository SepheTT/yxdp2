import ReactMarkdown from "react-markdown";
import remarkGfm from "remark-gfm";
import React, { type ReactNode } from "react";
import { remarkPlainLatex } from "@/lib/plain-latex";
import type { ResultSource } from "@/lib/api";
import { sourceLabel } from "./SourcePanel";

const { renderToStaticMarkup } = require("react-dom/server") as { renderToStaticMarkup: (body: ReactNode) => string };

// Source ids are matched in Markdown text nodes, after emphasis and lists have
// been parsed. An id inside a link, code, or raw HTML never becomes a button.
const INLINE_REF = /(?<![A-Za-z0-9])([PBRFS]\d{1,3})(?![A-Za-z0-9])/g;
const WRAPPED_REF = /【出处[：:]\s*([PBRFS]\d{1,3}(?:\s*[、,，;；]\s*[PBRFS]\d{1,3})*)\s*】/g;

type MarkdownNode = {
  type: string;
  value?: string;
  children?: MarkdownNode[];
  data?: Record<string, unknown>;
};

function sourcePlugin(refs: Record<string, ResultSource>) {
  const text = (value: string): MarkdownNode => ({ type: "text", value });
  const source = (id: string): MarkdownNode => ({ type: "resultSource", data: {
    hName: "button", hProperties: { "data-source-id": id }, hChildren: [],
  } });
  const inline = (value: string): MarkdownNode[] => {
    const parts: MarkdownNode[] = [];
    let end = 0;
    for (const match of value.matchAll(INLINE_REF)) {
      if (!Object.prototype.hasOwnProperty.call(refs, match[1])) continue;
      const at = match.index ?? 0;
      if (at > end) parts.push(text(value.slice(end, at)));
      parts.push(source(match[1]));
      end = at + match[0].length;
    }
    if (end < value.length) parts.push(text(value.slice(end)));
    return parts;
  };
  const replace = (value: string): MarkdownNode[] => {
    const parts: MarkdownNode[] = [];
    let end = 0;
    for (const match of value.matchAll(WRAPPED_REF)) {
      const at = match.index ?? 0;
      parts.push(...inline(value.slice(end, at)));
      const ids = [...match[1].matchAll(INLINE_REF)].map(m => m[1]);
      for (const id of ids) if (Object.prototype.hasOwnProperty.call(refs, id)) parts.push(source(id));
      if (ids.some(id => !Object.prototype.hasOwnProperty.call(refs, id))) parts.push(text("（出处未核实）"));
      end = at + match[0].length;
    }
    parts.push(...inline(value.slice(end)));
    return parts;
  };
  return () => (tree: MarkdownNode) => {
    const walk = (node: MarkdownNode) => {
      if (["link", "linkReference", "code", "inlineCode", "html"].includes(node.type)) return;
      if (!node.children) return;
      node.children = node.children.flatMap(child => {
        if (child.type === "text" && typeof child.value === "string") return replace(child.value);
        walk(child);
        return [child];
      });
    };
    walk(tree);
  };
}

/** The page and Word export share Markdown, escaping, and source-id handling. */
export function AuthorResultBody({ text, refs, selected = null, onSelect, exportMode = false }: {
  text: string; refs: Record<string, ResultSource>; selected?: string | null;
  onSelect?: (id: string) => void; exportMode?: boolean;
}) {
  return <ReactMarkdown remarkPlugins={[[remarkGfm, { singleTilde: false }], remarkPlainLatex, sourcePlugin(refs)]}
    components={{ button: ({ node }) => {
      const id = String(node?.properties?.["data-source-id"] || node?.properties?.dataSourceId || "");
      const source = refs[id];
      if (!source) return null;
      const label = sourceLabel(source, id, refs);
      if (exportMode) return <span>（{label}）</span>;
      const kind = source.source_kind;
      return <button type="button" onClick={() => onSelect?.(id)} aria-pressed={selected === id}
        title={label} aria-label={label}
        className={`mx-0.5 rounded px-1 text-sm underline-offset-2 ${selected === id ? "bg-primary text-primary-foreground" : "text-primary underline"}`}>
        {kind === "record" || kind === "record_fact" || kind === "mda_medcase" ? "病历" : kind === "table_object" ? "原表" : "依据"}
      </button>;
    } }}>{text}</ReactMarkdown>;
}

export function authorBodyWordHtml(text: string, refs: Record<string, ResultSource>): string {
  return renderToStaticMarkup(<AuthorResultBody text={text} refs={refs} exportMode />);
}

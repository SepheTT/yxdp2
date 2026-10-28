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
  // UI 优化：原来是 prose-sm（小一号 → 正文 12.25px、表格 10.5px，实测偏小难读）。
  // 改回 prose 基准（14px），表格单独提到 13px 并给单元格加内边距；table-fixed 保留，防宽表溢出被裁。
  className = "prose max-w-none overflow-x-hidden prose-table:w-full prose-table:table-fixed prose-table:text-[13px] prose-th:px-3 prose-th:py-2.5 prose-td:px-3 prose-td:py-2.5 prose-th:break-words prose-td:break-words prose-pre:whitespace-pre-wrap prose-pre:break-words prose-code:break-words",
}: {
  content: string;
  grounding?: KnowledgeGrounding | null;
  onSelectSource?: (sourceRef: string) => void;
  className?: string;
}) {
  const sources = useMemo(() => sourceBindings(grounding), [grounding]);
  // 展示层归一化（不改库里的正文）：把**独占一行的**「依据：《…》第 N 页」并回上一段末尾。
  // 为什么：模型经常写成"段落 + 空行 + 依据行"，markdown 会把依据行当成独立段落 ——
  // 渲染出来就是一个孤零零的 [1]（用户口径："这两个一是啥意思？一前一后，好奇怪的排列组合"）；
  // 而只用一个换行分隔时它又会贴在段尾，于是同一个页面里两种位置混着出现。
  // 并回段尾后，所有引用都统一落在句末 ✓ 与氢离子/DeepSeek 的行内引用一致。
  const normalizedContent = useMemo(() => inlineStandaloneCitations(content), [content]);
  const bindings = useMemo(() => new Map<string, CitationBinding>(), [normalizedContent, grounding]);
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
            // 引用角标按用户口径仿氢离子的**格式**并做成蓝色小胶囊：
            //   · 蓝色（浅蓝底 + 蓝字 + 淡蓝描边）比灰的更显眼，一眼能看出"这里可点"；
            //   · 标签只放**去扩展名的文档名**，宽度封顶 7.5em 并出省略号 ——
            //     注意必须用 inline-block + truncate（inline-flex 上 text-overflow 不生效，
            //     所以之前文字是"直接溢出"而不是"…"，看着密密麻麻）。
            //   · 序号与完整文件名挂在 title / aria-label 上。
            const rawLabel = (binding.source.document_name || "").trim() || String(children ?? "");
            const label = rawLabel.replace(/\.(pdf|docx?|xlsx?|pptx?|txt|md|csv)$/i, "");
            return (
              <button
                type="button"
                className="mx-1 inline-block max-w-[107px] truncate rounded-[4px] border border-[#e3e8f0] bg-[#f2f4f8] px-1.5 py-px align-baseline text-[10px] leading-[15px] text-[#5b6b85] transition-colors hover:border-[#d5dce7] hover:bg-[#e9edf4] focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
                title={`${binding.number}. ${binding.source.document_name}`}
                aria-label={`查看引用 ${binding.number}：${binding.source.document_name}`}
                data-testid="pi-inline-citation"
                onClick={() => onSelectSource?.(binding.source.source_ref)}
              >
                {label}
              </button>
            );
          },
        }}
      >
        {normalizedContent}
      </ReactMarkdown>
    </div>
  );
}

/**
 * 把独占一行的引用行（`依据：《文档》第 N 页`，可能还有前导 `+`）并到上一段末尾。
 *
 * 只动**整行就是引用**的情况（行首允许空白/`+`/`·`/`-` 这类前缀），
 * 段落中间本来就写在句末的引用不受影响；正文里其它 `依据：` 字样也不动。
 */
export function inlineStandaloneCitations(content: string): string {
  if (!content || !content.includes("依据")) return content;
  return content.replace(
    /\n[ \t]*(?:\n[ \t]*)?(?:[+·\-][ \t]*)?(依据：\s*《[^》\n]*》[^\n]*?第\s*\d+\s*页[^\n]*)\s*$/gm,
    " $1",
  );
}

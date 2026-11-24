import type { Nodes, Root } from "mdast";
import remarkGfm from "remark-gfm";
import remarkParse from "remark-parse";
import { unified, type PluggableList } from "unified";
import { remarkChineseMarkdownBold } from "./chinese-markdown-bold";
import { remarkPlainLatex } from "./plain-latex";

/** Interactive prose opts into Chinese bold recovery. Exports preserve their existing parse. */
export function markdownRemarkPlugins({ recoverChineseBold = false } = {}): PluggableList {
  return [
    [remarkGfm, { singleTilde: false }],
    ...(recoverChineseBold ? [remarkChineseMarkdownBold] : []),
    remarkPlainLatex,
  ];
}

function excerptText(node: Nodes, citationTokens: ReadonlySet<string>): string {
  if (node.type === "text") {
    return node.value.replace(/\[S\d+\]/g, token => citationTokens.has(token) ? "" : token);
  }
  if (node.type === "code" || node.type === "inlineCode") return node.value;
  if (node.type === "image" || node.type === "imageReference") return node.alt ?? "";
  if (node.type === "break") return " ";
  if ("children" in node) {
    const block = ["root", "blockquote", "list", "listItem", "table", "tableRow"].includes(node.type);
    return node.children.map(child => excerptText(child, citationTokens)).join(block ? " " : "");
  }
  return "";
}

/** Display-only text for search. Citation ids must be those authorized for this message. */
export function markdownExcerptText(content: string, citationIds: readonly string[] = []): string {
  const parser = unified().use(remarkParse).use(markdownRemarkPlugins({ recoverChineseBold: true }));
  const tree = parser.runSync(parser.parse(content), content) as Root;
  const tokens = new Set(citationIds.map(id => `[${id}]`));
  return excerptText(tree, tokens).replace(/\s+/g, " ").trim();
}

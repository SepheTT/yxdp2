/**
 * Chunk content classification for KB preview.
 * Frozen per plan D3 — do not change detection rules without updating the plan.
 */

// HTML 标签检测（单次全局匹配，覆盖 OCR 常见产出标签集）
const HTML_TAG_RE =
  /<(?:table|thead|tbody|tr|td|th|div|p|ul|ol|li|h[1-6]|span|br|img|section|article)\b/i;

// Markdown 语法检测（多行模式，覆盖标题/加粗/列表/代码块）
const MD_SYNTAX_RE = /(?:^#{1,6}\s|^\*\*|^[-*]\s|^\d+\.\s|^```)/m;

export type ChunkContentType = "html" | "markdown" | "mixed" | "text";

export function classifyChunkContent(text: string): ChunkContentType {
  try {
    const hasHtml = HTML_TAG_RE.test(text);
    const hasMd = MD_SYNTAX_RE.test(text);
    if (hasHtml && hasMd) return "mixed";
    if (hasHtml) return "html";
    if (hasMd) return "markdown";
    return "text";
  } catch {
    return "mixed"; // detection failure → fallback to <pre>
  }
}

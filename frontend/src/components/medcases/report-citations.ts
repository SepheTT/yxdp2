/**
 * 智能体报告「引用原文」附录的解析。
 *
 * 后端把引用固定排成：`## 引用原文` 小标题，之后每条引用一段 —— 首行是
 * `[S1] 病历事实（病案首页 第3页）`，往下是原文片段。原文片段本身也带固定行：
 * `# 病案首页`、`## 患者基本信息`、`- 患者ID: xxx`，标题前的 `#` 被转义成 `//#`。
 * 这里把这段附录拆成卡片数据，页面按卡片展示，正文里不再出现 `//#` 这类转义行。
 *
 * 只解析格式，不做业务判断；正文（附录之前的部分）原样返回。
 */

export type QuoteNode =
  | { kind: "section"; text: string }
  | { kind: "label"; text: string }
  | { kind: "field"; key: string; value: string }
  | { kind: "text"; text: string };

export type ReportCitation = {
  id: string;
  label: string;
  where: string;
  nodes: QuoteNode[];
};

export type ReportContentParts = { body: string; citations: ReportCitation[] };

const APPENDIX_TITLE = /^#{2}[ \t]*引用原文[ \t]*$/;
const ENTRY_HEADER = /^\[([^\]\s]+)\][ \t]*(.*)$/;
const HEADING = /^\/{0,2}(#{1,6})[ \t]+(.*\S)[ \t]*$/;
const FIELD = /^[-*][ \t]+([^：:]{1,24})[：:][ \t]*(\S.*)$/;
const LABEL_WITH_WHERE = /^(.*?)[（(]([^（）()]*)[）)][ \t]*$/;

/** 原文片段按固定行拆成小节标题、字段和普通文字。 */
export function parseCitationQuote(quote: string | null | undefined): QuoteNode[] {
  const nodes: QuoteNode[] = [];
  for (const raw of String(quote || "").split("\n")) {
    const line = raw.trim();
    if (!line) continue;
    const heading = HEADING.exec(line);
    if (heading) {
      nodes.push({
        kind: heading[1].length === 1 ? "section" : "label",
        text: heading[2],
      });
      continue;
    }
    const field = FIELD.exec(line);
    if (field) {
      nodes.push({ kind: "field", key: field[1].trim(), value: field[2].trim() });
      continue;
    }
    nodes.push({ kind: "text", text: line.replace(/^[-*][ \t]+/, "") });
  }
  return nodes;
}

/** 拆出正文和引用卡片；没有附录、或附录里一条引用都认不出时，正文原样返回。 */
export function splitCitationAppendix(
  markdown: string | null | undefined,
): ReportContentParts {
  const text = String(markdown || "");
  const lines = text.split("\n");
  let start = -1;
  for (let index = lines.length - 1; index >= 0; index -= 1) {
    if (APPENDIX_TITLE.test(lines[index].trimEnd())) {
      start = index;
      break;
    }
  }
  if (start < 0) return { body: text, citations: [] };
  const citations = parseCitationEntries(lines.slice(start + 1));
  if (!citations.length) return { body: text, citations: [] };
  return { body: lines.slice(0, start).join("\n").trimEnd(), citations };
}

function parseCitationEntries(lines: string[]): ReportCitation[] {
  const citations: ReportCitation[] = [];
  let quote: string[] = [];
  const flush = () => {
    if (!citations.length) return;
    const last = citations[citations.length - 1];
    if (!last.nodes.length) last.nodes = parseCitationQuote(quote.join("\n"));
    quote = [];
  };
  for (const line of lines) {
    const header = ENTRY_HEADER.exec(line.trim());
    if (header) {
      flush();
      const tail = (header[2] || "").trim();
      const withWhere = LABEL_WITH_WHERE.exec(tail);
      citations.push({
        id: header[1],
        label: (withWhere ? withWhere[1] : tail).trim() || "依据",
        where: (withWhere ? withWhere[2] : "").trim(),
        nodes: [],
      });
      continue;
    }
    if (citations.length) quote.push(line);
  }
  flush();
  return citations;
}

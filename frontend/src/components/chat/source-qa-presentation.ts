import type { Nodes } from "mdast";
import remarkParse from "remark-parse";
import { unified } from "unified";
import { markdownRemarkPlugins } from "@/lib/markdown-utils";

export type SourceQaSource = {
  text?: string;
  title?: string;
  page?: number;
  locator?: string;
  source_type?: string;
  match_label?: string;
  package_version?: string;
  data_license?: string;
  recognition_notice?: string;
  recognition?: {
    issue_codes?: string[];
    matrix_status?: string;
    empty_cell_count?: number;
    empty_cell_ids?: string[];
    schema_version?: string;
  };
};

export type SourceQaRetryScope = { doc_ids?: string[]; collection_ids?: string[]; file_ids?: string[] };

export type SourceQaResult = {
  version: string;
  turn_id: string;
  status?: string;
  question?: string;
  scope?: SourceQaRetryScope;
  sources?: Record<string, SourceQaSource>;
  completeness?: string;
  failure?: { kind?: string; stage?: string };
  technical_details?: { error_code?: string };
  runtime_limits?: import("@/lib/runtime-limit-visibility").RuntimeLimitVisibility;
  display?: {
    operation_notice?: { origin: string; turn_id: string; external_operations: string; text: string };
    retrieval_notice?: { origin: string; kind: string; reason?: string; text: string };
    answer_scope?: { host_gaps?: unknown[] };
  };
};

const citationPattern = /\[(S[1-9][0-9]*)\]/g;
const literalNodes = new Set(["link", "linkReference", "code", "inlineCode", "html", "image", "imageReference"]);
// The copy projection needs raw offsets, so parse with the shared syntax without running text transforms.
const parser = unified().use(remarkParse).use(markdownRemarkPlugins());

export function isSourceQaResult(value: unknown): value is SourceQaResult {
  if (!value || typeof value !== "object") return false;
  const result = value as Partial<SourceQaResult>;
  return !!result.turn_id && (result.version === "source-qa/v1" || result.version === "source-qa/v2");
}

export function sourceQaFailureReason(result: SourceQaResult): string {
  if (result.status === "cancelled") return "已停止";
  switch (result.failure?.kind) {
    case "timeout": return "没能在规定时间内查完";
    case "capacity": return "有些资料未能读完，请缩小提问范围";
    case "reading_consistency": return "资料已变化，请确认所选资料";
    case "verification": return "未能核对出处";
  }
  return ({
    retrieving: "未能查完资料", supplementing: "未能查完资料",
    reading: "未能读完资料", verifying: "未能核对出处",
  } as Record<string, string>)[result.failure?.stage ?? ""] || "这次没能完成回答";
}

const ordinal = "[0-9〇零一二三四五六七八九十百千]+";
const locationOrdinal = new RegExp(`^(?:第\\s*)?${ordinal}(?:\\s*[-~–—至]\\s*${ordinal})?\\s*(?:页|行|段|条|章|节|款|项)$`);
const locationDate = /^(?:\d{4}[-/]\d{1,2}[-/]\d{1,2}|\d{4}年\d{1,2}月\d{1,2}日)$/;
const locationHeading = /^(?:[【《（(][\u3400-\u9fff][\u3400-\u9fff\d、，（）() /-]{0,44}[】》）)]|[\u3400-\u9fff][\u3400-\u9fff、（）() ]{0,40}(?:章|节|条款|用药|说明))$/;
const locationNumberedItem = new RegExp(`^(?:段落|条目)\\s*${ordinal}$`);

const citationFileExtension = /\.(?:pdf|docx?|txt|md|rtf|xlsx?|pptx?)$/i;
const amount = String.raw`\d+(?:[.,]\d+)?`;
const measure = "[μµu]g|mcg|mg|kg|g|ml|l|iu|mmol|毫克|微克|毫升|克|国际单位";
const perUnit = "小时|分钟|秒|天|日|周|月|片|粒|贴|支|瓶|袋|喷|滴|次|hr|min|day|h|s|d";
const citationSpecification = new RegExp(
  String.raw`${amount}(?:\s*[/／+×]\s*${amount})*\s*(?:${measure})(?:\s*[/／+×]\s*${amount}\s*(?:${measure}))*(?:\s*[/／]\s*(?:${amount}\s*)?(?:${measure}|${perUnit}))*(?![a-z])`, "gi",
);

function citationTitleParts(source?: SourceQaSource) {
  const full = source?.title?.trim() || "资料";
  const stem = full.replace(citationFileExtension, "") || full;
  const fileParts = /^(.+)[-－—_]([^-－—_]+)[-－—_](\s*\d[^-－—_]*)$/.exec(stem);
  const specificationFile = fileParts && fileParts[3].match(citationSpecification) ? fileParts : null;
  const name = source?.source_type === "label_package"
    ? stem.replace(/\s*[（(].*$/, "") || stem
    : specificationFile?.[1] ?? stem;
  const characters = Array.from(name.trim());
  const shortName = characters.length > 22 ? characters.slice(0, 22).join("") + "…" : characters.join("");
  const prefix = specificationFile ? stem.slice(0, -specificationFile[3].length) : stem;
  const specifications: string[] = prefix.match(citationSpecification) ?? [];
  // Keep the whole specification segment, even when its unit is unfamiliar.
  if (specificationFile) specifications.push(specificationFile[3].trim());
  const missing = [...new Set(specifications)].filter(specification => !shortName.includes(specification));
  const compact = [shortName, ...missing].join(" ");
  const expanded = specificationFile ? `${compact} · ${specificationFile[2].trim()}` : stem;
  return { full, stem, compact, expanded };
}

export function sourceQaCitationLabels(sources: Record<string, SourceQaSource>): Map<string, string> {
  const entries = Object.entries(sources).map(([id, source]) => ({ id, source, ...citationTitleParts(source) }));
  const titles = new Map(entries.map(entry => [entry.id, entry.compact]));
  const labelKey = (label: string) => label.replace(/\s+/g, " ").trim();
  function distinctTitlesByLabel(labels: Map<string, string>) {
    const groups = new Map<string, Set<string>>();
    for (const entry of entries) {
      const label = labelKey(labels.get(entry.id)!);
      const originals = groups.get(label) ?? new Set<string>();
      originals.add(entry.full);
      groups.set(label, originals);
    }
    return groups;
  }

  // Sections of one title share a name. Distinct titles restore only as much
  // of their saved qualifiers as needed within this answer.
  for (const field of ["expanded", "stem"] as const) {
    const groups = distinctTitlesByLabel(titles);
    for (const entry of entries) {
      if (groups.get(labelKey(titles.get(entry.id)!))!.size > 1) titles.set(entry.id, entry[field]);
    }
  }
  const labels = new Map(entries.map(entry => [entry.id, sourceQaLabel(entry.source, titles.get(entry.id))]));
  const groups = distinctTitlesByLabel(labels);
  const occupied = new Set(groups.keys());
  const colliding = new Set<string>();
  for (const originals of groups.values()) {
    if (originals.size > 1) originals.forEach(full => colliding.add(full));
  }

  // Reserve the full button text, including its location, and keep the same
  // number for each cited location of the same title.
  for (const full of colliding) {
    const locations = entries.filter(entry => entry.full === full);
    let number = 1;
    let candidates: string[];
    do {
      candidates = locations.map(entry => sourceQaLabel(entry.source, `${titles.get(entry.id)}（资料 ${number}）`));
      number += 1;
    } while (candidates.some(label => occupied.has(labelKey(label))));
    locations.forEach((entry, index) => {
      const label = candidates[index];
      occupied.add(labelKey(label));
      labels.set(entry.id, label);
    });
  }
  return labels;
}

export function sourceQaLabel(source?: SourceQaSource, visibleTitle?: string): string {
  const title = visibleTitle ?? (source?.title?.trim() || "资料");
  const locator = typeof source?.locator === "string" ? source.locator.trim() : "";
  const positions = locator.split(/\s*[·｜|，,]\s*|(?<=[页日条节】])\s+(?=第\s*\d|\d{4}[-/])|(?<=\d)\s+(?=第\s*\d)/)
    .filter(part => locationOrdinal.test(part) || locationDate.test(part) || locationHeading.test(part) || locationNumberedItem.test(part));
  const page = source?.page;
  if (typeof page === "number" && Number.isInteger(page) && page > 0 && !positions.some(part => part.endsWith("页"))) {
    positions.push(`第 ${page} 页`);
  }
  return `${title} · ${[...new Set(positions)].join(" · ") || "原文片段"}`;
}

const hostHeadings = new Set([
  "内容据原件整理，使用时请对照原文。",
  "文献依据 · 程序识别；人工核验状态未确认。",
]);
const hostReasons = new Map([
  ["程序识别；人工核验状态未确认", "这段文字还未确认是否经人工核对，请对照原文。"],
  ["图中文字，请对照原图；不包含图中连线或路径。", "图中的文字请对照原图，连线和路径未核对。"],
  ["PDF 文字层核对未确认一致，本次采用 MinerU 识别结果。", "有些文字与原页未核对一致，请对照原页。"],
  ["表头或行列关系尚待核对，以程序识别结果为准。", "表头或行列关系还需对照原表。"],
  ["引用的表格有空白格，空白处没有补写，也没有据此判断某项不存在或不适用。", "表格的空白处不能用来判断某项不存在或不适用。"],
  ["存在空单元格，不能补齐符号或据此推断否定结论。", "表格的空白处不能用来判断某项不存在或不适用。"],
]);

export function sourceQaLegacyRecognitionNotice(source?: SourceQaSource): string | undefined {
  if (source?.recognition || typeof source?.recognition_notice !== "string") return undefined;
  const notice = source.recognition_notice.trim();
  if (!notice) return undefined;
  return hostReasons.get(notice) || (/^[\u3400-\u9fff\d，。；、：！？，（）「」《》\s]+$/.test(notice)
    ? notice : "内容据原件整理，使用时请对照原文。");
}

function citationOffsets(body: string) {
  const matches: { id: string; start: number; end: number }[] = [];
  function walk(node: Nodes) {
    if (literalNodes.has(node.type)) return;
    if (node.type === "text") {
      const start = node.position?.start.offset;
      const end = node.position?.end.offset;
      if (start == null || end == null) return;
      const raw = body.slice(start, end);
      for (const match of raw.matchAll(citationPattern)) {
        const offset = match.index;
        if (raw[offset - 1] !== "\\") matches.push({ id: match[1], start: start + offset, end: start + offset + match[0].length });
      }
    } else if ("children" in node) {
      node.children.forEach(walk);
    }
  }
  walk(parser.parse(body));
  return matches;
}

/** Display- and clipboard-only. The stored answer and its proof remain untouched. */
export function prepareSourceQaAnswer(result: SourceQaResult, raw: string) {
  const legacyNotice = /^\*\*资料问答 · 未独立语义核验\*\*\s*\n\n/;
  const legacyUnverified = result.version === "source-qa/v1" && legacyNotice.test(raw);
  let body = legacyUnverified ? raw.replace(legacyNotice, "") : raw;
  const sources = result.sources ?? {};
  const reasons = new Set<string>();
  if (legacyUnverified) reasons.add("回答未经再次核对，请按出处查看原文。");
  for (const source of Object.values(sources)) {
    const recognition = source.recognition;
    if (!recognition || source.source_type === "label_package") continue;
    const codes = Array.isArray(recognition.issue_codes) ? recognition.issue_codes : [];
    if (codes.some(code => ["source_pdf_bbox_text_mismatch", "source_pdf_text_layer_differs", "text_layer_unmappable"].includes(code))) {
      reasons.add("有些文字与原页未核对一致，请对照原页。");
    }
    if (["untrusted", "unknown"].includes(recognition.matrix_status ?? "")) reasons.add("表头或行列关系还需对照原表。");
    if ((recognition.empty_cell_count ?? 0) > 0 || recognition.empty_cell_ids?.length) {
      reasons.add("表格的空白处不能用来判断某项不存在或不适用。");
    }
  }
  const lastBlock = parser.parse(body).children.at(-1);
  const lastOffset = lastBlock?.position?.start.offset;
  if (lastBlock?.type === "paragraph" && lastOffset != null) {
    const [heading, ...lines] = body.slice(lastOffset).trimEnd().split(/\r?\n/);
    if (hostHeadings.has(heading)) {
      const remaining = lines.filter(line => {
        const match = /^\[S[1-9][0-9]*\] (.+)$/.exec(line);
        const reason = match && hostReasons.get(match[1]);
        if (reason) reasons.add(reason);
        return !reason;
      });
      if (!lines.length || remaining.length !== lines.length) {
        body = [body.slice(0, lastOffset).trimEnd(), remaining.join("\n")].filter(Boolean).join("\n\n");
      }
    }
  }

  const bodyTree = parser.parse(body);
  const footer = [...bodyTree.children].reverse().find(node => {
    const offset = node.position?.start.offset;
    return offset != null && (node.type === "heading" || node.type === "paragraph")
      && /^\s*(?:#{1,6}\s+)?(?:\*\*)?(?:出处|来源)(?:[：:])?(?:\*\*)?(?:[：:])?(?=\s|\[|$)/.test(body.slice(offset).split(/\r?\n/, 1)[0]);
  });
  const footerOffset = footer?.position?.start.offset;
  if (footerOffset != null) {
    const rest = body.slice(footerOffset).replace(/^\s*(?:#{1,6}\s+)?(?:\*\*)?(?:出处|来源)(?:[：:])?(?:\*\*)?(?:[：:])?\s*/, "");
    const matches = citationOffsets(rest);
    let residue = rest.replace(citationPattern, "");
    for (const {id} of matches) {
      const source = sources[id];
      if (!source) continue;
      const page = source.page;
      for (const label of [source.title, source.locator, page && `第 ${page} 页`, page && `第${page}页`]) {
        if (label) residue = residue.split(label).join("");
      }
    }
    residue = residue.replace(/^\s*(?:[-*•]|\d+[.)、])\s*/gm, "").replace(/[\s,，、;；.。·《》〈〉【】\[\]（）():：<>-]+/g, "");
    if (matches.length && !residue && matches.every(({id}) => Object.prototype.hasOwnProperty.call(sources, id))) {
      const main = body.slice(0, footerOffset).trimEnd();
      const used = new Set(citationOffsets(main).map(({id}) => id));
      const extra = [...new Set(matches.map(({id}) => id))].filter(id => !used.has(id));
      body = [main, extra.length ? extra.map(id => `[${id}]`).join(" ") : ""].filter(Boolean).join("\n\n");
    }
  }
  const positions = citationOffsets(body);
  let previous = 0;
  let copy = "";
  for (const match of positions) {
    copy += body.slice(previous, match.start);
    copy += Object.prototype.hasOwnProperty.call(sources, match.id) ? `（${sourceQaLabel(sources[match.id])}）` : "（这处出处未能核对）";
    previous = match.end;
  }
  copy += body.slice(previous);
  return { body, reasons: [...reasons], copy: [copy, ...reasons].filter(Boolean).join("\n\n") };
}

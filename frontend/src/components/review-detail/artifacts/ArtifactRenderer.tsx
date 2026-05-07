"use client";

import type { CaseReviewArtifact } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Table, TableBody, TableCell, TableHead, TableHeader, TableRow } from "@/components/ui/table";

type SectionRecord = {
  section_id?: string;
  block_type?: string;
  title?: string;
  data?: unknown;
};

function asRecord(value: unknown): Record<string, unknown> {
  return typeof value === "object" && value !== null && !Array.isArray(value)
    ? (value as Record<string, unknown>)
    : {};
}

function text(value: unknown): string {
  if (value === null || value === undefined) return "-";
  if (typeof value === "string") return value.trim() || "-";
  if (typeof value === "number" || typeof value === "boolean") return String(value);
  return JSON.stringify(value);
}

function label(value: string): string {
  return value.replace(/_/g, " ");
}

function StructuredFieldsBlock({ data }: { data: unknown }) {
  const record = asRecord(data);
  const entries = Object.entries(record);
  if (!entries.length) return <p className="text-sm text-muted-foreground">暂无结构化字段。</p>;
  return (
    <dl className="grid gap-2 sm:grid-cols-2">
      {entries.map(([key, value]) => (
        <div key={key} className="rounded-md border border-border-faint bg-secondary/50 px-3 py-2">
          <dt className="text-badge text-muted-foreground">{label(key)}</dt>
          <dd className="mt-1 text-sm leading-6 text-foreground">{text(value)}</dd>
        </div>
      ))}
    </dl>
  );
}

function TableBlock({ data }: { data: unknown }) {
  const rowsValue = asRecord(data).rows;
  const rows = Array.isArray(rowsValue) ? rowsValue.filter((item) => typeof item === "object" && item !== null) : [];
  const keys: string[] = [];
  for (const row of rows) {
    for (const key of Object.keys(row as Record<string, unknown>)) {
      if (!keys.includes(key)) keys.push(key);
    }
  }
  if (!rows.length || !keys.length) return <p className="text-sm text-muted-foreground">暂无表格数据。</p>;
  return (
    <div className="overflow-x-auto rounded-md border border-border-faint">
      <Table>
        <TableHeader>
          <TableRow>
            {keys.map((key) => (
              <TableHead key={key} className="whitespace-nowrap text-xs">
                {label(key)}
              </TableHead>
            ))}
          </TableRow>
        </TableHeader>
        <TableBody>
          {rows.map((row, index) => {
            const record = row as Record<string, unknown>;
            return (
              <TableRow key={index}>
                {keys.map((key) => (
                  <TableCell key={key} className="min-w-[120px] align-top text-sm leading-6">
                    {text(record[key])}
                  </TableCell>
                ))}
              </TableRow>
            );
          })}
        </TableBody>
      </Table>
    </div>
  );
}

function RecommendationListBlock({ data }: { data: unknown }) {
  const itemsValue = asRecord(data).items;
  const items = Array.isArray(itemsValue) ? itemsValue : [];
  if (!items.length) return <p className="text-sm text-muted-foreground">暂无建议。</p>;
  return (
    <ol className="list-decimal space-y-2 pl-5 text-sm leading-6 text-foreground">
      {items.map((item, index) => (
        <li key={index}>{text(item)}</li>
      ))}
    </ol>
  );
}

function NarrativeBlock({ data }: { data: unknown }) {
  const record = asRecord(data);
  const value = record.text ?? data;
  return <p className="whitespace-pre-wrap text-sm leading-7 text-foreground">{text(value)}</p>;
}

function degradedBannerText(reason: string): string {
  if (reason === "decision_tree_no_parsed_text") {
    return "未读取到病历文本，决策树未能评估。请补充病历文本后重新运行。";
  }
  if (reason === "decision_tree_keyword_scan_demo") {
    return "本结果由 PPI/SUP 决策树关键词扫描生成（开发演示），请按原始病历复核所有命中条件后再使用。";
  }
  if (reason === "weighted_scoring_no_input_values") {
    return "未提供可评分字段，无法形成可靠综合评价。请补充药品资料、价格或院内采购记录后重新运行。";
  }
  return "本 artifact 使用本地保底结构生成，原始模型输出未形成完整章节。请按原始病历逐项复核后再使用。";
}

function warningBannerText(code: string): string {
  if (code === "weighted_scoring_text_scan_requires_review") {
    return "部分评分来自文本关键词扫描，请按指南原文、药品资料或采购记录人工复核。";
  }
  if (code === "weighted_scoring_partial_input_values") {
    return "部分评分字段缺失，当前评分可能偏保守，请补充结构化资料后复核。";
  }
  if (code === "weighted_scoring_local_extensions_ignored") {
    return "本院扩展规则尚未参与当前评分，当前结果未计入本地扩展。";
  }
  if (code === "weighted_scoring_no_input_values") {
    return "未提供可评分字段，请补充资料后重新运行。";
  }
  return code || "生成过程中产生提示，请人工复核。";
}

function SectionBlock({ section }: { section: SectionRecord }) {
  const type = String(section.block_type || "narrative");
  return (
    <section className="space-y-3 rounded-md border border-border-faint bg-card px-4 py-3">
      <div className="flex items-center justify-between gap-3">
        <h4 className="text-sm font-semibold text-foreground">{section.title || section.section_id || "未命名章节"}</h4>
        <Badge variant="outline">{type}</Badge>
      </div>
      {type === "structured_fields" ? <StructuredFieldsBlock data={section.data} /> : null}
      {type === "table" ? <TableBlock data={section.data} /> : null}
      {type === "recommendation_list" ? <RecommendationListBlock data={section.data} /> : null}
      {type !== "structured_fields" && type !== "table" && type !== "recommendation_list" ? (
        <NarrativeBlock data={section.data} />
      ) : null}
    </section>
  );
}

export default function ArtifactRenderer({ artifact }: { artifact: CaseReviewArtifact }) {
  const content = asRecord(artifact.content_json);
  const meta = asRecord(content._meta);
  const degradedReason = typeof meta.degraded_reason === "string" ? meta.degraded_reason : "";
  const warnings = Array.isArray(content._warnings) ? content._warnings : [];
  const warningTexts = warnings
    .map((warning) => warningBannerText(String(asRecord(warning).code || "")))
    .filter(Boolean);
  const sections = Array.isArray(content.sections)
    ? (content.sections.filter((item) => typeof item === "object" && item !== null) as SectionRecord[])
    : [];
  if (!sections.length) {
    return (
      <div className="rounded-md border border-border-faint bg-secondary px-4 py-3 text-sm text-muted-foreground">
        暂无可渲染章节。
      </div>
    );
  }
  return (
    <div className="space-y-3">
      {degradedReason ? (
        <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs leading-5 text-warning-fg">
          {degradedBannerText(degradedReason)}
        </div>
      ) : null}
      {warningTexts.length ? (
        <div className="rounded-md border border-warning-border bg-warning-bg px-3 py-2 text-xs text-warning-fg">
          <div className="font-medium">{warningTexts.length} 条生成提示，请人工复核。</div>
          <ul className="mt-1 list-disc space-y-1 pl-4 leading-5">
            {warningTexts.map((item, index) => (
              <li key={`${item}-${index}`}>{item}</li>
            ))}
          </ul>
        </div>
      ) : null}
      {sections.map((section, index) => (
        <SectionBlock key={section.section_id || index} section={section} />
      ))}
    </div>
  );
}

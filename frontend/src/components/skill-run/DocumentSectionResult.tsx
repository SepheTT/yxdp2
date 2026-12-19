import React, { useState } from "react";
import {CheckCompletion} from "./CheckCompletion";
import type {CheckCompletionValue} from "@/lib/check-result-completion";
import { CitationOriginalImages, type CitationVisualRequest } from "@/components/chat/CitationOriginalImages";
import { KnowledgeSourcePreviewDialog } from "@/components/knowledge-sources/KnowledgeSourcePreviewDialog";

const record = (value: unknown): Record<string, unknown> => value !== null && typeof value === "object" && !Array.isArray(value) ? value as Record<string, unknown> : {};
const list = (value: unknown): unknown[] => Array.isArray(value) ? value : [];
const labels: Record<string, string> = { complete: "有行完成", no_entries_declared: "本次回答称没有条目", partial: "部分完成", failed: "失败", pending: "待处理", running: "运行中" };

const reasons: Record<string, string> = { boundary_pending: "边界待补", unread_source: "原文尚未完整交付", structure_gap: "结构缺口", no_entries_declaration_missing: "空段缺少无条目说明或检查范围", invalid_json: "结果格式不完整", column_mismatch: "本段栏目不一致", table_alignment_unknown: "表格位置关系待核", table_matrix_untrusted: "表格矩阵需人工核对", unmapped_original_units: "部分原文尚未覆盖" };

function sectionStatus(section: Record<string, unknown>) {
  const status = String(section.status ?? "pending");
  return section.entry_status === "no_entries_declared" && status !== "no_entries_declared"
    ? "本次回答称可读范围内没有条目" : labels[status] ?? status;
}

function SectionGaps({ section }: { section: Record<string, unknown> }) {
  return <>
    {[section.reason, ...list(section.gaps)].filter(Boolean).map(v => reasons[String(v)] ?? String(v)).join("；")}
    {section.no_entries_reason ? <p>无条目说明：{String(section.no_entries_reason)}</p> : null}
    {list(section.gap_units).length > 0 && <div>未覆盖或结构待核单元：<ul>{list(section.gap_units).map((value, index) => {
      const unit = record(value);
      return <li key={index}>{String(unit.unit_id || unit.chunk_id || "未知单元")}（第{String(unit.page_no ?? "?")}页）：{String(unit.excerpt || "原文片段不可用，须打开原文核对")}</li>;
    })}</ul><p>按页定位到相邻段，需人工对照原文。</p></div>}
    {list(section.excluded_units).length > 0 && <p>按阅读范围排除 {list(section.excluded_units).length} 个页眉、页脚或参考信息单元，详见下载文件。</p>}
  </>;
}

export function documentSectionVisualRows(value: unknown): CitationVisualRequest[][] {
  const seen = new Set<string>();
  return list(record(value).rows).map(item => {
    const row = record(item);
    const origins = list(row.origins).map(record);
    const runId = row.source_run_id ?? (origins.length === 1 ? origins[0].child_run_id : undefined);
    return list(row.basis).flatMap((entry, i) => {
      const basis = record(entry);
      const ref = basis.source_ref;
      if (typeof runId !== "string" || typeof ref !== "string" || typeof basis.page_no !== "number"
        || basis.page_no < 1 || String(basis.document_id || "").startsWith("label:")) return [];
      const path = `/skill-runs/${encodeURIComponent(runId)}/knowledge-sources/${encodeURIComponent(ref)}/citation-visuals`;
      if (seen.has(path)) return [];
      seen.add(path);
      return [{path, label: `出处 ${i + 1} · ${String(basis.document_name ?? "资料")} · 第 ${basis.page_no} 页`}];
    });
  });
}

export function DocumentSectionResult({ value }: { value: unknown }) {
  const [source, setSource] = useState<{ runId: string; ref: string; page: number; name: string } | null>(null);
  const table = record(value);
  const columns = list(table.columns).map(String);
  const pageGaps = list(table.page_gaps).map(record);
  const coverage = record(table.selection_coverage);
  const visualRows = documentSectionVisualRows(value);
  return <div className="space-y-4">
    <CheckCompletion value={table.result_completion as CheckCompletionValue | undefined} />
    {pageGaps.length > 0 && <ul aria-label="不可读原文" className="text-sm">
      {pageGaps.map(gap => <li key={`${String(gap.document_id)}-${String(gap.page_no)}`}>{String(gap.notice)}</li>)}
    </ul>}
    {typeof coverage.selected === "number" && typeof coverage.available === "number" &&
      <p className="text-sm">本次试跑选了 {coverage.selected} 段，材料共 {coverage.available} 段。</p>}
    <p className="text-sm">已保存 {list(table.rows).length} 行</p>
    <p className="text-sm text-muted-foreground">逐段完成与依据核对不证明条目已穷尽；无条目声明须对照原文。</p>
    <div className="overflow-auto"><table className="w-full text-sm"><caption className="text-left font-medium">整理结果</caption><thead><tr>{[...columns, "依据核对", "需人工原因", "原文依据", "来源段"].map(c => <th key={c} className="p-2 text-left">{c}</th>)}</tr></thead>
      <tbody>{list(table.rows).map((item, index) => {
        const row = record(item);
        const cells = record(row.cells);
        const origins = list(row.origins).map(record);
        const runId = row.source_run_id ?? (origins.length === 1 ? origins[0].child_run_id : undefined);
        return <tr key={index} className="border-t">
          {columns.map(c => <td key={c} className="p-2 align-top whitespace-pre-wrap">{String(cells[c] ?? "")}</td>)}
          <td className="p-2 align-top">{String(row.status ?? "需人工")}</td>
          <td className="p-2 align-top whitespace-pre-wrap">{list(row.review_reasons).map(String).join("；")}</td>
          <td className="p-2 align-top whitespace-pre-wrap">{list(row.basis).map((entry, i) => {
            const basis = record(entry);
            const name = String(basis.document_name ?? "资料");
            const page = basis.page_no;
            const ref = basis.source_ref;
            const label = `《${name}》第${String(page ?? "?")}页`;
            return <p key={i}>{typeof runId === "string" && typeof ref === "string" && typeof page === "number" && page > 0
              ? <button type="button" className="text-primary underline" onClick={() => setSource({ runId, ref, page, name })}>{label}</button>
              : label}：{String(basis.quote ?? "")}</p>;
          })}<CitationOriginalImages requests={visualRows[index] || []} /></td>
          <td className="p-2 align-top">{origins.map(o => String(o.item_key ?? "")).join(", ")}</td>
        </tr>;
      })}</tbody></table></div>
    <div className="overflow-auto"><table className="w-full text-sm"><caption className="text-left font-medium">逐段完成清单</caption><thead><tr>{["章节/页段", "状态", "行数", "原因与缺口"].map(c => <th key={c} className="p-2 text-left">{c}</th>)}</tr></thead><tbody>{list(table.sections).map((item, index) => { const s = record(item); return <tr key={String(s.item_key ?? index)} className="border-t"><td className="p-2">第{String(s.section_index ?? index + 1)}段 · {String(s.document_name || s.document_id || "")} {list(s.section_path).join(" / ") || "页段"} · {list(s.pages).join(", ")}</td><td className="p-2">{sectionStatus(s)}{s.reused ? " · 沿用上次结果" : ""}{s.needs_manual || s.status === "partial" ? "；需人工核对" : ""}</td><td className="p-2">{String(s.row_count ?? 0)}</td><td className="p-2"><SectionGaps section={s} /></td></tr>; })}</tbody></table></div>
    {source && <KnowledgeSourcePreviewDialog open onOpenChange={open => { if (!open) setSource(null); }}
      owner={{ runtime: "skill_run", runId: source.runId }} sourceRef={source.ref} initialPage={source.page} docTitle={source.name} />}
  </div>;
}

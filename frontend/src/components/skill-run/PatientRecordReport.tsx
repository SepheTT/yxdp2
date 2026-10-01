"use client";

import React from "react";
import { recordReportStatus } from "@/lib/patient-record-report";

type Statuses = { record_evidence_status: string; basis_status: string; clinical_review_status: string };
type RecordRef = { source_ref: string; excerpt: string; page_no: number; unit_id: string;
  start?: number; end?: number;
  physical_spans?: { unit_id: string; chunk_start: number; chunk_end: number }[];
  quality?: string; recognition?: string; scan_origin?: boolean; page_handwriting_signal?: boolean };
type Fact = Statuses & { fact_id: string; dimension: string; assertion: string; raw_fields: Record<string, string>; record_refs: RecordRef[] };
type BasisRef = { source_ref: string; document_name: string; page_no: number; excerpt: string };
type Mention = { field: string; start: number; end: number; text: string };
type Issue = Statuses & { problem: string; trigger: string; reasoning: string; recommendation: string;
  fact_ids: string[]; basis_refs: BasisRef[]; unreferenced_mentions: Mention[] };
export type PatientRecordReportValue = Statuses & {
  encounter_ref: { encounter_id: string; version_id: string };
  facts: Fact[]; issues: Issue[]; gaps: { code: string; fact_ids: string[] }[];
};

function StatusLine({ value }: { value: Statuses }) {
  return <p className="text-sm text-muted-foreground">病历引用：{recordReportStatus(value.record_evidence_status)} · 依据：{recordReportStatus(value.basis_status)} · 临床：待药师审核</p>;
}

function issueText(report: PatientRecordReportValue, issue: Issue, field: "problem" | "trigger" | "reasoning" | "recommendation") {
  // S3 offsets count Unicode code points (Python), not JavaScript UTF-16 units.
  const chars = Array.from(issue[field]);
  for (const mention of [...(issue.unreferenced_mentions || [])].filter((m) => m.field === field).sort((a, b) => b.start - a.start)) {
    chars.splice(mention.start, 0, "【未核实】");
  }
  return chars.join("").replace(/\{(fact|basis):([^{}]+)\}/g, (_match, kind: string, id: string) => {
    if (kind === "fact") {
      const fact = report.facts.find((f) => f.fact_id === id && f.record_evidence_status === "verified");
      return fact ? `[${id}] ${fact.assertion}` : "【未核实】";
    }
    const basis = issue.basis_refs.find((r) => r.source_ref === id);
    return basis ? `${basis.document_name}（第${basis.page_no}页）：${basis.excerpt}` : "【未核实】依据";
  });
}

export function PatientRecordReport({ report }: { report: PatientRecordReportValue }) {
  const verified = report.facts.filter((f) => f.record_evidence_status === "verified");
  const issues = report.issues.filter((i) => i.record_evidence_status !== "blocked");
  const blocked = report.facts.length - verified.length + report.issues.length - issues.length;
  return <div className="space-y-5" data-testid="patient-record-report">
    <StatusLine value={report} />
    <section className="space-y-3" aria-label="已核实原文事实">
      <h2 className="text-base font-semibold text-primary">已核实原文事实</h2>
      <p className="text-sm text-muted-foreground">仅核对字面来源；原文识别的不确定性仍需人工核对。</p>
      {!verified.length ? <p>暂无已核实原文事实。</p> : verified.map((fact) => <article key={fact.fact_id} className="space-y-2 rounded-md border border-border p-3 text-sm">
        <p className="whitespace-pre-wrap">[{fact.fact_id}] {fact.assertion}</p>
        <dl className="space-y-1">{Object.entries(fact.raw_fields).map(([key, value]) => <div key={key}><dt className="inline font-medium">{key}：</dt><dd className="inline">{value}</dd></div>)}</dl>
        {fact.record_refs.map((ref, index) => {
          const spans = (ref.physical_spans || []).filter((span) =>
            (ref.end === undefined || span.chunk_start < ref.end) &&
            (ref.start === undefined || span.chunk_end > ref.start));
          const units = [...new Set(spans.length ? spans.map((span) => span.unit_id) : [ref.unit_id])];
          return <div key={`${ref.source_ref}-${index}`} className="space-y-1">
            {units.map((unit, unitIndex) => {
              const query = new URLSearchParams({ version: report.encounter_ref.version_id,
                page: String(ref.page_no), unit });
              return <a key={unit} className="mr-3 text-primary underline"
                href={`/patient-records/${encodeURIComponent(report.encounter_ref.encounter_id)}?${query}`}>
                原文 · 第 {ref.page_no} 页{units.length > 1 ? ` · 来源 ${unitIndex + 1}` : ""}
              </a>;
            })}
            <blockquote className="whitespace-pre-wrap border-l-2 border-border pl-3">{ref.excerpt}</blockquote>
            {ref.quality || ref.recognition ? <p className="text-muted-foreground">识别质量：{ref.quality} {ref.recognition}</p> : null}
            {ref.scan_origin ? <p>扫描来源，请核对原页。</p> : null}
            {ref.page_handwriting_signal ? <p>含手写内容，请人工核对。</p> : null}
          </div>;
        })}
      </article>)}
    </section>
    <section className="space-y-3" aria-label="模型分析（待药师审核）">
      <h2 className="text-base font-semibold text-primary">模型分析（待药师审核）</h2>
      {!issues.length ? <p>暂无可展示的模型分析。</p> : issues.map((issue, index) => <article key={index} className="space-y-2 rounded-md border border-border p-3 text-sm">
        <StatusLine value={issue} />
        {([['problem', '问题点'], ['trigger', '触发条件'], ['reasoning', '推理链路'], ['recommendation', '建议动作']] as const).map(([field, label]) =>
          <p key={field} className="whitespace-pre-wrap"><span className="font-medium">{label}：</span>{issueText(report, issue, field)}</p>)}
        <p>事实引用：{issue.fact_ids.join('、')}</p>
        {issue.basis_refs.map((ref) => <p key={ref.source_ref}>依据：{ref.document_name}（第 {ref.page_no} 页） · {ref.excerpt}</p>)}
      </article>)}
    </section>
    {blocked ? <p role="status">已阻断 {blocked} 项，未作为已核实事实或模型分析展示。</p> : null}
    {report.gaps.map((gap, index) => <p key={index} className="text-sm">信息缺口：{gap.code}</p>)}
  </div>;
}

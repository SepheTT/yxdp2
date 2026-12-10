"use client";
import {ItemReviewControl} from "@/components/result-view/ItemReviews";
import {CheckCompletion, repeatsFailureNotice} from "./CheckCompletion";
import type {CheckCompletionValue} from "@/lib/check-result-completion";
import {resultVisibility, resultVisibilityNotice, type ResultDisplay} from "@/lib/result-visibility";
import { CheckItemsReport, type CheckItemsReportValue, type PacketPresentation } from "./CheckItemsReport";
import type { PacketResultSummary } from "./packet-result-model";

import { ReportSources, type OriginalSource } from "./ReportSources";
import React, { useState } from "react";
import { getSupplementSource, downloadSupplementSource, type SupplementSource } from "@/lib/api";
import { recordReportStatus } from "@/lib/patient-record-report";
import { ReportNotes } from "./ReportNotes";
import { AdminTechnicalDetails } from "@/components/shared/AdminTechnicalDetails";

type Statuses = { record_evidence_status: string; basis_status: string; clinical_review_status: string };
type RecordRef = OriginalSource & Partial<SupplementSource> & { source_ref: string; excerpt: string; page_no: number|null; unit_id: string;
  start?: number; end?: number;
  physical_spans?: { unit_id: string; chunk_start: number; chunk_end: number }[];
  quality?: string | Record<string, unknown>; recognition?: string; recognition_notice?: string; scan_origin?: boolean; page_handwriting_signal?: boolean };
type Fact = Statuses & { fact_id: string; dimension: string; assertion: string; raw_fields: Record<string, string>; record_refs: RecordRef[]; model_text_status?: string; source_type?: string };
type BasisRef = Partial<SupplementSource> & { source_ref: string; document_name: string; page_no: number; excerpt: string };
type Mention = { field: string; start: number; end: number; text: string };
type Issue = Statuses & { issue_id?: string; problem: string; trigger: string; reasoning: string; recommendation: string;
  display_fields?: { problem: string; trigger: string; reasoning: string; recommendation: string; original_sources: OriginalSource[] };
  evidence_floor_verdict?: string; evidence_floor_reasons?: string[];
  fact_ids: string[]; basis_refs: BasisRef[]; unreferenced_mentions: Mention[] };
type Gap = { code: string; fact_ids: string[]; detail?: string; detail_origin?: string; citation_eligible?: boolean; entry_ids?: string[] };
export type PatientRecordReportValue = Statuses & {
  result_completion?: CheckCompletionValue;
  reading_notice?: string;
  display?: ResultDisplay;
  record_identity?: { label: string };
  encounter_ref: { encounter_id: string; version_id: string };
  facts: Fact[]; issues: Issue[]; gaps?: Gap[];
  summary_notes?: ({ text: string; fact_ids?: string[]; unverified_fact_ids?: string[] } | { issue: Issue })[];
  supplement_conflicts?: {field: string; record_fact_id: string; record_value: string; supplement_fact_id: string; supplement_value: string}[];
  ledger_status?: string;
  ledger?: { entry_id: string; name: string; source_role: string; verdict: string; reason: string; fact_ids?: string[]; basis_refs?: BasisRef[] }[];
  ledger_missing_entries?: { entry_id: string; name: string; source_role: string }[];
  material_coverage?: { expected_count: number; delivered_count: number; pending_count: number; question_scoped?: boolean; original_read_count?: number };
};
// Fallback for old model gaps without detail; same sentences as the text report.
const MODEL_GAP_DETAILS: Record<string, string> = {
  record_evidence_missing: "本次回答提示：病历中未找到所需记载，需人工核对",
  basis_not_found: "本次回答提示：未找到可核对的依据，需人工核实",
  coverage_incomplete: "本次回答提示：部分内容未能完成核查，需人工复核",
  recognition_uncertain: "本次回答提示：原文识别存疑，需人工核对",
};

function gapText(gap: Gap) {
  if (gap.detail && gap.detail_origin === 'model') {
    return `${gap.code === 'record_evidence_missing' ? '病历未记载：' : ''}${gap.detail}（回答自述，不能作为引用依据）`;
  }
  return gap.detail || MODEL_GAP_DETAILS[gap.code] || gap.code;
}

function sourceLocation(ref: Partial<SupplementSource> & {page_no?: number}) {
  const loc = ref.location;
  return loc?.sheet ? `${loc.sheet} · 第${loc.row}行 · ${loc.cell}` : `第${loc?.page_no ?? ref.page_no}页`;
}

function SupplementSourceControl({ source }: { source: Partial<SupplementSource> & {source_ref: string} }) {
  const [visible, setVisible] = useState<SupplementSource | null>(null);
  const [error, setError] = useState("");
  const [busy, setBusy] = useState(false);
  async function read(download = false) {
    if (!source.general_run_id) return;
    setBusy(true); setError("");
    try {
      if (download) await downloadSupplementSource(source.general_run_id, source.source_ref);
      else setVisible(await getSupplementSource(source.general_run_id, source.source_ref));
    } catch (caught) { setVisible(null); setError(caught instanceof Error ? caught.message : "您无权读取这份补充资料"); }
    finally { setBusy(false); }
  }
  return <div className="space-y-1">
    <p>{source.channel === "supplement_reference" ? "参考资料（只作依据）" : "病人补充资料"} · {source.document_name} · {sourceLocation(source)}</p>
    <button className="mr-3 text-primary underline" type="button" disabled={busy} onClick={() => void read()}>查看补充原文</button>
    <button className="text-primary underline" type="button" disabled={busy} onClick={() => void read(true)}>下载原文件</button>
    {visible && <blockquote className="whitespace-pre-wrap">{visible.excerpt}</blockquote>}
    {error && <p role="alert">{error}</p>}
  </div>;
}

function StatusLine({ value }: { value: Statuses }) {
  return <p className="text-sm text-muted-foreground">病历原文：{recordReportStatus(value.record_evidence_status)} · 依据：{recordReportStatus(value.basis_status)} · 临床：{recordReportStatus(value.clinical_review_status)}</p>;
}

export function PatientRecordVerificationDetails({report}: {report: PatientRecordReportValue}) {
  return <><StatusLine value={report} />{report.issues.filter(issue => issue.record_evidence_status !== 'blocked').map((issue, index) =>
    <div key={index}>问题 {index + 1}<StatusLine value={issue} /></div>)}</>;
}

function issueText(report: PatientRecordReportValue, issue: Issue, field: "problem" | "trigger" | "reasoning" | "recommendation") {
  if (issue.display_fields) return issue.display_fields[field];
  // Older reports may lack the service's display projection.
  const suffix = issue.unreferenced_mentions?.some(mention => mention.field === field) ? '（本段部分内容未核实）' : '';
  return (issue[field] + suffix).replace(/\{(fact|basis):([^{}]+)\}/g, (_match, kind: string, id: string) => {
    if (kind === "fact") {
      const fact = report.facts.find((f) => f.fact_id === id && f.record_evidence_status === "verified");
      return fact ? "（见原文出处）" : "【未核实】";
    }
    const basis = issue.basis_refs.find((r) => r.source_ref === id);
    return basis ? "（见原文出处）" : "【未核实】依据";
  });
}

export function PatientRecordReport({ report, technical, runId, packetSummary, packetPresentation, authorReferenceId, headerStatus, referenceReasonInAuthor, capacityReasonInAuthor, runFailureShown }: {
  report: PatientRecordReportValue | CheckItemsReportValue; technical?: boolean; runId?: string;
  packetSummary?: PacketResultSummary; packetPresentation?: PacketPresentation; authorReferenceId?: string; headerStatus?: string; referenceReasonInAuthor?: boolean;
  capacityReasonInAuthor?: boolean; runFailureShown?: boolean;
}) {
  if ('schema_version' in report && report.schema_version === 'check_items/v1') return <CheckItemsReport report={{...report, packet_presentation:packetPresentation}}
    tableSource={runId ? {runId, itemIndex: 'current'} : undefined} packetSummary={packetSummary} authorReferenceId={authorReferenceId}
    headerStatus={headerStatus} referenceReasonInAuthor={referenceReasonInAuthor} capacityReasonInAuthor={capacityReasonInAuthor}
    technicalAccess={technical} />;
  return <LegacyPatientRecordReport report={report as PatientRecordReportValue} technical={technical} headerStatus={headerStatus}
    runFailureShown={runFailureShown} />;
}

function LegacyPatientRecordReport({ report, technical, headerStatus, runFailureShown }: {
  report: PatientRecordReportValue; technical?: boolean; headerStatus?: string; runFailureShown?: boolean;
}) {
  const gaps = report.gaps ?? [];
  const {shown: ledger, counts} = resultVisibility(report.ledger || [], report.display);
  const notice = (report.ledger_missing_entries || []).length ? `没查成 ${(report.ledger_missing_entries || []).length} 项（缺失台账）` : report.issues.length || gaps.length || !report.result_completion?.can_claim_clear ? '' : resultVisibilityNotice(counts, (report.ledger || []).length);
  const verified = report.facts.filter((f) => f.record_evidence_status === "verified");
  const issues = report.issues.filter((i) => i.record_evidence_status !== "blocked");
  const blocked = report.facts.length - verified.length + report.issues.length - issues.length;
  const notes = (report.summary_notes || []).map((note) => {
    if ("issue" in note) return (["problem", "trigger", "reasoning", "recommendation"] as const)
      .map((field) => issueText(report, note.issue, field)).filter((text) => text.trim()).join("；");
    return note.text + (note.unverified_fact_ids?.length ? "（引用的病历内容未核实到原文）" : "");
  });
  const ledgerGroups: [string,string][] = [['issue', '见问题'], ['class_confirmation_required', '需人工确认药物类别'],
    ['partial_checked', '部分检查，需人工核对'], ['not_checked', '没查成'], ['no_concern', '未见可疑'],
    ['not_applicable', '不适用'], ['out_of_scope', '范围外']];
  for (const verdict of new Set(ledger.map(row => row.verdict))) {
    if (!verdict.startsWith('issue:') && !ledgerGroups.some(([code]) => code === verdict)) ledgerGroups.push([verdict, verdict]);
  }
  return <div className="space-y-5" data-testid="patient-record-report">
    <p className="font-medium">{report.record_identity?.label || "病历"}</p>
    <CheckCompletion technical={technical} value={report.result_completion} showStatus={!headerStatus} runFailureShown={runFailureShown} />
    <AdminTechnicalDetails authorized={technical === true} title="引用核对技术详情">
      {() => <PatientRecordVerificationDetails report={report} />}
    </AdminTechnicalDetails>
    {!!verified.length && <details className="space-y-3" aria-label="已核实原文事实"><summary>查看出处（已核实原文事实 {verified.length} 项）</summary>
      <h2 className="text-base font-semibold text-primary">已核实原文事实</h2>
      <p className="text-sm text-muted-foreground">仅核对字面来源；原文识别的不确定性仍需人工核对。</p>
      {verified.map((fact) => <article key={fact.fact_id} className="space-y-2 rounded-md border border-border p-3 text-sm">
        <p title={fact.fact_id} className="whitespace-pre-wrap">{fact.assertion}</p>
        {fact.model_text_status === "unverified" ? <p className="text-amber-700">回答中所写的原文未能核实；这里展示从材料中补齐的原文。</p> : null}
        <dl className="space-y-1">{Object.entries(fact.raw_fields).map(([key, value]) => <div key={key}><dt className="inline font-medium">{key}：</dt><dd className="inline">{value}</dd></div>)}</dl>
        {fact.source_type === "supplemental_patient_data" && <p>补充病人事实（独立列出，未合并病历中心）</p>}
        {fact.record_refs.map((ref, index) => {
          if (ref.channel === "supplemental_patient_data") return <div key={ref.source_ref}>
            <SupplementSourceControl source={ref} /><blockquote className="whitespace-pre-wrap">{ref.excerpt}</blockquote>
          </div>;
          if (ref.locator || ref.locators?.length || ref.original_locations?.length) return <ReportSources key={`${ref.source_ref}-${index}`} sources={[ref]} encounterRef={report.encounter_ref} />;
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
            {ref.recognition_notice && <p className="text-muted-foreground">{ref.recognition_notice}</p>}
            {ref.scan_origin ? <p>扫描来源，请核对原页。</p> : null}
            {ref.page_handwriting_signal ? <p>含手写内容，请人工核对。</p> : null}
          </div>;
        })}
      </article>)}
    </details>}
    {(report.supplement_conflicts || []).map((conflict, index) => <div key={index} role="status" className="rounded border p-3 text-sm">
      <p>信息不一致，需人工核对：{conflict.field}</p>
      <p title={conflict.record_fact_id}>病历中心：{conflict.record_value}</p>
      <p title={conflict.supplement_fact_id}>补充资料：{conflict.supplement_value}</p>
    </div>)}
    {([false, true] as const).map(manual => {
      const group = issues.map((issue, index) => ({issue, index})).filter(({issue}) => (issue.evidence_floor_verdict === "需人工") === manual);
      if (!group.length) return null;
      const title = manual ? "需人工" : "发现的问题";
      return <section key={title} className="space-y-3" aria-label={title}>
      <h2 className="text-base font-semibold text-primary">{title}</h2>
      {group.map(({issue, index}) => <article key={index} id={`patient-record-issue-${issue.issue_id || `I${index + 1}`}`} className="space-y-2 rounded-md border border-border p-3 text-sm">
        <p className="font-medium">问题 {issue.issue_id || index + 1}</p>
        {issue.evidence_floor_verdict === "需人工" && <p>部分出处不足，保留已核实来源；{issue.evidence_floor_reasons?.join("；") || "请人工核对缺失依据"}</p>}
        {!manual && [issue.record_evidence_status, issue.basis_status].some(status => ['partial', 'unverified', 'not_found'].includes(status)) &&
          <span className="text-xs text-warning-fg">出处待核</span>}
        {([['problem', '问题点'], ['trigger', '触发条件'], ['reasoning', '推理链路'], ['recommendation', '建议动作']] as const).map(([field, label]) =>
          <p key={field} className="whitespace-pre-wrap"><span className="font-medium">{label}：</span>{issueText(report, issue, field)}</p>)}
        <details><summary>查看出处</summary><ReportSources sources={issue.display_fields?.original_sources || issue.fact_ids.flatMap((id) => report.facts.find((f) => f.fact_id === id)?.record_refs || [])} encounterRef={report.encounter_ref} />
        {issue.basis_refs.map((ref) => ref.channel === "supplement_reference" ? <div key={ref.source_ref}>
          <SupplementSourceControl source={ref} /><p>依据：{ref.excerpt}</p>
        </div> : <p key={ref.source_ref}>依据：{ref.document_name}（第 {ref.page_no} 页） · {ref.excerpt}</p>)}</details>
        <ItemReviewControl path={`issues/${report.issues.indexOf(issue)}`}/>
      </article>)}
    </section>;
    })}
    {!issues.length && report.result_completion?.can_claim_clear && <p>完整检查后未发现问题。</p>}
    <ReportNotes notes={notes} />
    {!!(report.ledger?.length || report.ledger_missing_entries?.length || report.ledger_status && report.ledger_status !== "not_applicable") &&
    <section className="space-y-3" aria-label="逐药检查台账">
      <h2 className="text-base font-semibold text-primary">逐药检查台账</h2>
      {notice && <p role="status">{notice}</p>}
      {(report.ledger_missing_entries || []).length ? <div role="alert" className="text-red-600">
        <p>缺失台账条目，报告仅部分覆盖：</p>
        <ul>{report.ledger_missing_entries!.map((entry) => <li key={entry.entry_id}><span title={entry.entry_id}>{entry.name}</span></li>)}</ul>
      </div> : null}
      {!report.ledger_status || report.ledger_status === "not_applicable" ? null :
        ledgerGroups.map(([group, label]) => {
          const rows = ledger.filter((row) => group === 'issue' ? row.verdict.startsWith('issue:') : row.verdict === group);
          if (!rows.length && (group === 'no_concern' || group === 'not_applicable' || group === 'out_of_scope')) return <p key={group}>{label}（{counts[group] || 0}）</p>;
          return <div key={group} className="space-y-2"><h3 className="font-medium">{label}（{rows.length}）</h3>
            <table className="w-full text-left text-sm" aria-label={label}><thead><tr><th>药品 / 条目</th><th>分区</th><th>结论</th><th>原因</th></tr></thead>
              <tbody>{rows.map((row) => <tr key={row.entry_id} className="border-t border-border">
                <td title={row.entry_id}>{row.name}</td>
                <td>{row.source_role === 'order' ? '医嘱' : '出院带药'}</td>
                <td>{group === 'issue' ? <a className="text-primary underline" href={`#patient-record-issue-${row.verdict.slice(6)}`}>见问题 {row.verdict.slice(6)}</a> : label}</td>
                <td className="whitespace-pre-wrap">{row.reason}<LedgerSources report={report} row={row} /><ItemReviewControl path={`ledger/${(report.ledger || []).indexOf(row)}`}/></td>
              </tr>)}</tbody>
            </table></div>;
        })}
    </section>}
    {blocked ? <p role="status">有 {blocked} 项已被拦下，未作为已核实事实或分析结果展示。</p> : null}
    {!report.result_completion?.no_usable_result && gaps.filter(gap => !(gap.code === 'coverage_incomplete' && runFailureShown && (!gap.detail || repeatsFailureNotice(gap.detail))))
      .filter(gap => !(gap.code === 'coverage_incomplete'
      && gap.detail?.startsWith('存在未交付原文、未完成检查或预算收尾，需人工复核')
      && report.result_completion?.reader_attention?.some(item => item.sources.includes('coverage_gap'))))
      .map((gap, index) => <p key={index} className="text-sm">信息缺口：{gapText(gap)}</p>)}
    {report.reading_notice && <p className="text-sm">{report.reading_notice}</p>}
  </div>;
}

function LedgerSources({report, row}: {report: PatientRecordReportValue; row: NonNullable<PatientRecordReportValue['ledger']>[number]}) {
  const ids = new Set([...(row.fact_ids || []), ...report.issues.filter((i,index) => row.verdict === `issue:${i.issue_id || `I${index+1}`}`).flatMap(i => i.fact_ids)]);
  const originals = report.facts.filter(f => ids.has(f.fact_id)).flatMap(f => f.record_refs);
  return <details><summary>查看出处</summary>
    <ReportSources sources={originals} encounterRef={report.encounter_ref} />
    {(row.basis_refs || []).map(ref => <p key={ref.source_ref}>依据：{ref.document_name}（第 {ref.page_no} 页） · {ref.excerpt}</p>)}
    {!originals.length && !row.basis_refs?.length && <p>本项未附可定位的出处，需人工核对。</p>}
  </details>;
}

"use client";
import {CheckCompletion} from "./CheckCompletion";
import {resultObjectLabel} from '@/lib/result-reader-labels';
import type {CheckCompletionValue} from "@/lib/check-result-completion";
import { MarkedText } from "@/components/result-view/MarkedText";
import {resultVisibility, resultVisibilityNotice, type ResultDisplay} from "@/lib/result-visibility";

import {citationLocationLabel} from '@/lib/patient-record-location';
import { ReportSources } from './ReportSources';
import type { OriginalSource } from './ReportSources';
import { ReportNotes } from './ReportNotes';
import { downloadSupplementSource, getSupplementSource } from '@/lib/api';
import { useState } from 'react';
import {PacketCheckItemsReport} from './PacketCheckItemsReport';

export type CheckItem = {
  object_id: string; check_id: string; object_name: string; object_source_role?: string; check_label: string;
  conclusion_code: 'issue' | 'no_concern' | 'manual_required' | 'not_checked' | 'not_applicable' | 'out_of_scope';
  origin?: 'model' | 'host_missing' | 'host_scope';
  completion_state?: 'done' | 'manual_required' | 'not_checked';
  conclusion: string; proposed_conclusion?: string; proposed_conclusion_code?: string; reason: string; recommendation: string;
  basis: (OriginalSource & { quote: string; wire_ref?: string; role: 'object_original' | 'reference_original' | 'local_rule_original' | 'background' | 'calculation'; source_role?: string; rule_id?: string; skill_version_id?: string; general_run_id?: string; channel?: string; row?: number })[];
  basis_status: { object_original: string; reference_original: string; local_rule_original?: string }; evidence_floor_verdict: string;
  gap_reasons: string[]; review_reasons?: string[]; rejected_citations?: { code: string }[]; clinical_review_status: string;
  raw_answer?: {label?: string; reason?: string; recommendation?: string} | null;
  normalized_label?: string | null; adoption_status?: 'adopted' | 'rejected' | 'not_adopted';
  execution_status?: 'completed' | 'uncompleted' | 'host_completed';
  policy_applied?: boolean; policy_notice?: string; general_policy_topic_refs?: string[];
  evidence_warnings?: {code: string; ref?: string; mentions?: unknown}[];
  preparation_warnings?: {code: string; notice: string; discarded_count: number; discarded: {segment_id: string; proposal_index: number; code?: string; relation_gap?: unknown}[]}[];
};
export type CheckItemsReportValue = {
  result_completion?: CheckCompletionValue;
  display?: ResultDisplay;
  schema_version: 'check_items/v1'; record_reading_contract?: 'bound_document_items_v1';
  table_review_contract?: 'frozen_table_items_v1'; table_ref?: {file_id: string; sheet: string; row_indices: number[]; source_type: string}; overall_verdict?: string;
  evidence_policy?: string;
  coverage_snapshot?: {local_rule_snapshot?: unknown; object_ids?: string[]; check_ids?: string[]; packet_v2?: {answer_contract?: {label_aliases: Record<string, string>}; [key: string]: unknown}};
  preparation_coverage?: {narrative?: {counts?: {rejected?: number}; segments?: {status: string}[]};
    background_delivery?: {referenced_count:number;not_used_count:number;unread_count:number;all_retained_fallback:boolean;
      candidates:{row_id:string;name:string|null;source:string;time:(string|null)[];reason:string;referenced:boolean;unread:boolean}[]}};
  encounter_ref?: { encounter_id: string; version_id: string }; items: CheckItem[];
  object_scope?: {mode: 'scope_first/v1'; excluded_objects: number; call_usage?: {http_attempts: number; logical_calls: number; prompt_tokens: number | null; unknown_usage_attempts: number}; decisions: {object_id: string; decision: string; scope_quote?: string; reason?: string; check_ids?: string[]; items?: CheckItem[]}[]};
  record_identity?: { label: string };
  completion: { status: string; expected_pairs: number; addressed_pairs: number; resolved_pairs: number;
    model_pairs?: number; host_pairs?: number; uncompleted_pairs?: number; clinical_manual_pairs?: number;
    scope_excluded_objects?: number; uncertain_objects?: number; host_scope_pairs?: number; scope_checked_pairs?: number; assessed_pairs?: number;
    model_submitted_pairs: number; host_missing_pairs: number; stop_reason: string | null; counts: Record<string, number> };
  clinical_review_status: string;
};
const labels = { issue: '问题提示', no_concern: '未见可疑', manual_required: '需人工', not_checked: '没查成', not_applicable: '不适用', out_of_scope: '范围外' };
const basisLabel = (v: string) => ({ verified: '引文已核对', '已核对依据': '引文已核对', partial: '部分核实', unverified: '未核实', not_found: '未找到', not_required: '本项不要求' }[v] || v);
function Supplement({ source }: { source: CheckItem['basis'][number] }) {
  const [error,setError]=useState('');
  const [text,setText]=useState('');
  async function open(download=false) {
    if (!source.general_run_id) return;
    try {
      if(download) await downloadSupplementSource(source.general_run_id,source.source_ref);
      else setText((await getSupplementSource(source.general_run_id,source.source_ref)).excerpt);
      setError('');
    } catch(e) { setText('');setError(e instanceof Error ? e.message : '无法读取补充原文'); }
  }
  return <div><button type="button" className="mr-3 text-primary underline" onClick={()=>void open()}>查看补充原文</button>
    <button type="button" className="text-primary underline" onClick={()=>void open(true)}>下载原文件</button>
    {text && <blockquote className="whitespace-pre-wrap">{text}</blockquote>}{error && <p role="alert">{error}</p>}</div>;
}
// Mirrors runtime_limits.conclusion_notice: 需人工 is a delivered conclusion, only 未检查 is unfinished,
// and the reason shown is the platform's own (the model's reasoning stays on the item).
const completionState = (i: CheckItem) => i.completion_state || (i.conclusion_code === 'not_checked' ? 'not_checked'
  : i.conclusion_code === 'manual_required' || i.gap_reasons.length ? 'manual_required' : 'done');
const pendingReason = (i: CheckItem) => i.conclusion_code === 'not_checked' ? (i.reason || '尚未形成该项检查结论').replace(/^【未检查】/, '')
  : [...new Set(i.review_reasons || [])].join('；') || '模型判为需人工，理由见该项';
export function conclusionNotice(items: CheckItem[]) {
  const n = { done: 0, manual_required: 0, not_checked: 0 };
  items.forEach(i => { n[completionState(i)] += 1; });
  const head = `已给出结论 ${items.length - n.not_checked}/${items.length} 项（已核对 ${n.done}，需人工 ${n.manual_required}${n.not_checked ? `，未检查 ${n.not_checked}` : ''}）`;
  const parts = ([['not_checked', '未检查'], ['manual_required', '需人工']] as const).flatMap(([state, title]) => {
    const groups = new Map<string, number>();
    items.filter(i => completionState(i) === state).forEach(i => {
      const key = JSON.stringify([i.check_label, pendingReason(i)]);
      groups.set(key, (groups.get(key) || 0) + 1);
    });
    return groups.size ? [`${title}：${[...groups].map(([key, count]) => { const [label, reason] = JSON.parse(key) as string[]; return `${label} ${count} 项——${reason}`; }).join('；')}`] : [];
  });
  return head + parts.map(p => `。${p}`).join('');
}
export function CheckItemsReport({ report, showDiagnostics = true, inProgress = false }: { report: CheckItemsReportValue; showDiagnostics?: boolean; inProgress?: boolean }) {
  if (report.evidence_policy === 'layered_evidence/v1' || report.coverage_snapshot?.packet_v2)
    return <PacketCheckItemsReport report={report} inProgress={inProgress}/>;
  const c=report.completion;
  const priority = (item: CheckItem) => item.conclusion_code === 'issue' ? 0
    : item.conclusion_code === 'manual_required' || item.completion_state === 'manual_required' ? 1
    : item.conclusion_code === 'not_checked' || item.completion_state === 'not_checked' ? 2 : 3;
  const {shown, counts} = resultVisibility(report.items, report.display);
  const visibleItems = shown.sort((a, b) => priority(a) - priority(b));
  const notice = inProgress || (!report.result_completion?.can_claim_clear && !counts.issue && !counts.manual_required && !counts.not_checked)
    ? "" : resultVisibilityNotice(counts, report.items.length);
  const table = report.table_review_contract === 'frozen_table_items_v1';
  const local = Boolean(report.coverage_snapshot?.local_rule_snapshot) || report.items.some(i=>i.basis_status.local_rule_original !== undefined);
  return <div className="space-y-4" data-testid="patient-record-report">
    {report.object_scope && <section aria-label="范围核对汇总" className="space-y-2">
      <p>{report.overall_verdict || '范围判断待药师核对'}</p>
      <p>范围外对象 {report.object_scope.excluded_objects} 个 · 范围已核对 {c.scope_checked_pairs ?? 0} 项 · 检查已执行 {c.assessed_pairs ?? 0} 项</p>
    </section>}
    {!inProgress && <CheckCompletion value={report.result_completion} />}
    {!inProgress && <p role="status">{conclusionNotice(report.items)}</p>}
    <p className="font-medium">{table ? `表格对象 · ${report.table_ref?.sheet} · 原行 ${report.table_ref?.row_indices.join('、')}` : report.record_identity?.label || '病案号未确认'}</p>
    {table && <p>总体结论：{report.overall_verdict}</p>}
    <p>临床：待药师审核</p>
    <p>仅表示引文与原文一致，不代表数值计算和推理已核对。</p>
    {showDiagnostics && <p>已交代 {c.addressed_pairs}/{c.expected_pairs} 组合 · 已核对 {c.resolved_pairs} 组合 · 模型提交 {c.model_submitted_pairs} · 宿主补缺 {c.host_missing_pairs}</p>}
    <p>{Object.entries(labels).map(([code,label])=>`${label} ${counts[code] || 0} 项`).join(' · ')}</p>
    {!report.result_completion?.runtime_limits?.message && <ReportNotes notes={c.stop_reason ? [`停止原因：${({input_cap:'单次输入已达到模型的有效容量',cumulative_input_cap:'本次累计输入额度已用完',time_cap:'本次检查时间已用完'} as Record<string,string>)[c.stop_reason] || '本次已停止，请查看逐项未完成原因'}${table && c.status === 'complete' && c.host_missing_pairs === 0 ? '（各项结论已全部提交）' : ''}`] : []} />}
    <section className="space-y-3" aria-label="逐项检查结果">
      {!report.items.length && <p>无对象</p>}
      {notice && <p role="status">{notice}</p>}
      {visibleItems.map(item=><article key={`${item.object_id}:${item.check_id}`} className="space-y-2 rounded-md border border-border p-3 text-sm">
        <h3 className="font-medium">{resultObjectLabel(item.object_name, [...new Set(report.items.map(i=>i.object_id))].indexOf(item.object_id)+1)} · {item.check_label} · {labels[item.conclusion_code]}</h3>
        {item.completion_state && <p>完成状态：{{done:'已完成',manual_required:'需人工',not_checked:'未检查'}[item.completion_state]}</p>}
        <p>引文核对：{basisLabel(item.evidence_floor_verdict)} · 待药师审核</p>
        <p className="whitespace-pre-wrap">结论：<MarkedText text={item.conclusion} /></p>
        {item.proposed_conclusion && <p className="whitespace-pre-wrap">待核原判断：<MarkedText text={item.proposed_conclusion} /></p>}
        <p className="whitespace-pre-wrap">原因：<MarkedText text={item.reason} /></p><p className="whitespace-pre-wrap">建议动作：<MarkedText text={item.recommendation} /></p>
        <p>{table ? '表格对象引文' : '病历对象引文'}：{basisLabel(item.basis_status.object_original)} · 规范资料引文：{basisLabel(item.basis_status.reference_original)}{local && <> · 本院规则引文：{basisLabel(item.basis_status.local_rule_original || 'not_required')}</>}</p>
        {item.gap_reasons.length>0 && <p>缺口：{(item.review_reasons || item.gap_reasons).join('；')}</p>}
        {item.rejected_citations?.map((r,i)=><p key={i}>引用未接受：{r.code}</p>)}
         <details><summary>查看出处</summary>{item.basis.map((b,i)=><div key={`${b.source_ref}:${i}`}>
          <p>{b.role==='local_rule_original' ? '本院规则原文' : local ? (b.role==='object_original' ? '对象原文' : '指南·说明书原文') : b.role==='object_original'?(table ? '表格对象原文' : '病历对象原文'):'规范资料原文'} · {b.document_name} · {b.role==='local_rule_original' ? `${b.rule_id} · 技能版本 ${b.skill_version_id}` : table && b.role==='object_original' ? `第${b.row}行` : citationLocationLabel(b)}</p>
          <blockquote className="whitespace-pre-wrap">{b.quote}</blockquote>
          {b.channel?.startsWith('supplement') ? <Supplement source={b} /> : b.role==='object_original' && !table && report.encounter_ref ?
            <ReportSources sources={[{...b,excerpt:b.quote}]} encounterRef={report.encounter_ref} /> : null}
        </div>)}</details>
      </article>)}
    </section>
  </div>;
}

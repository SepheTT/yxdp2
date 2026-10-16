"use client";

import {useState} from 'react';
import {Button} from '@/components/ui/button';
export type CheckRunnerSummaryValue = {
  clear_count?: number;
  rows: {total: number; included: number; reference: number; unassigned: number; scope_pending: number; unchecked: number};
  cells: {expected: number; judged: number; manual_required: number; not_checked: number; technical_incomplete: number};
  pending_scope: {objects: number; rows: number}; zero_cell_objects: number; source_unresolved: number; status: string;
  pairs: {total: number; counts: Record<string,number>; sources: string[]};
  row_details: {item_index: number; row: number; category: string; reason: string}[];
  trial_status?: {status?: string; label?: string} | null;
};
const categories: Record<string,string> = {included:'纳入检查',reference:'作参考',unassigned:'没归属',scope_pending:'没判出来',unchecked:'尚未检查'};
export function CheckRunnerSummary({summary}: {summary: CheckRunnerSummaryValue}) {
  const [open,setOpen]=useState<'rows' | 'cells' | null>(null);
  const {rows:r,cells:c,pairs:p}=summary;
  return <section className="space-y-3" aria-label="三个保证">
    <p role="status">{summary.trial_status?.label || '这个能力还没用样例试做过，首次使用请核对结果'}</p>
    <p>共 {r.total} 行 —— 纳入检查 {r.included}、作参考 {r.reference}、没归属 {r.unassigned}、没判出来 {r.scope_pending}、尚未检查 {r.unchecked}
      <Button size="sm" variant="link" onClick={()=>setOpen(open==='rows'?null:'rows')}>查看</Button></p>
    <p>应查 {c.expected} 格 —— 已判断 {c.judged}、需人工 {c.manual_required}、未检查 {c.not_checked}（其中技术未完成 {c.technical_incomplete}）
      <Button size="sm" variant="link" onClick={()=>setOpen(open==='cells'?null:'cells')}>查看</Button></p>
    {summary.clear_count !== undefined && <p>其余 {summary.clear_count} 项未见问题</p>}
    <p>每个结论都能点开看原表哪一行、依据哪段原文；引用对不上的 {summary.source_unresolved} 条已标“待人工核对”</p>
    <p>相互作用：核对 {p.total} 对 —— 命中 {p.counts.hit || 0}、已查未收录 {p.counts.not_listed || 0}、名称未映射 {p.counts.unmapped || 0}、库内无此条目 {p.counts.out_of_library || 0}
      （数据：{p.sources.join('；') || '未记录来源'}；未收录不代表安全） · 对照库未接入 {p.counts.db_unavailable || 0}</p>
    {summary.pending_scope.objects>0 && <p>尚待范围判断：{summary.pending_scope.objects} 个对象、{summary.pending_scope.rows} 行；查全尚未完成。</p>}
    {summary.zero_cell_objects>0 && <p>无需检查的组 {summary.zero_cell_objects} 个</p>}
    {open==='rows' && <div className="rounded-md border p-3">{summary.row_details.map(d=><p key={`${d.item_index}:${d.row}`}>第{d.row}行 · {categories[d.category]}{d.reason ? `：${d.reason}` : ''}</p>)}</div>}
    {open==='cells' && <p>展开下方各组的“核查清单”，查看结论、缺口与出处。</p>}
  </section>;
}

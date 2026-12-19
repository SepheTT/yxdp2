"use client";
import {ItemReviewControl} from '@/components/result-view/ItemReviews';
import {CheckCompletion} from "./CheckCompletion";
import type {CheckCompletionValue} from "@/lib/check-result-completion";
import { CitationOriginalImages, type CitationVisualRequest } from "@/components/chat/CitationOriginalImages";
import {resultVisibility, resultVisibilityNotice, type ResultDisplay} from "@/lib/result-visibility";

import {useState} from 'react';
import {Tabs, TabsContent, TabsList, TabsTrigger} from '@/components/ui/tabs';
import {Table, TableBody, TableCell, TableHead, TableHeader, TableRow} from '@/components/ui/table';
import {Button} from '@/components/ui/button';
import {KnowledgeSourcePreviewDialog} from '@/components/knowledge-sources/KnowledgeSourcePreviewDialog';
import {skillRunKnowledgeSourceOwner} from '@/lib/knowledge-source-preview';

type Unit = {unit_id: string; text: string; scope_ids: string[]; status: string; reason_label: string; reason: string;
  source: {file_id?: string; file_hash?: string; sheet?: string; row?: number; item_index?: number; quote?: string}};
/** Long object text (a whole row or message) is shortened in titles; the full text stays in the tooltip. */
const LABEL_MAX = 40;
export function shortLabel(text: string): string {
  const flat = String(text ?? "").replace(/\s+/g, " ").trim();
  return flat.length > LABEL_MAX ? `${flat.slice(0, LABEL_MAX)}…` : flat;
}

type Cell = {check_id: string; target_id: string; target_label: string; code: string; code_label: string;
  explanation: string; gap?: string | null; gap_label?: string; unit_ids: string[]; basis_ids: string[]; pair_ids: string[]};
export type BasisGap = {module_label: string; unit_id: string; reason_code: string; reason_label: string};
export type CheckRunnerReportValue = {
  result_completion?: CheckCompletionValue;
  schema_version: 'check_runner/v1'; kind: 'object';
  result_scope?: 'issues' | 'all';
  display?: ResultDisplay;
  binding: {run_id: string; table_ref: {file_id: string; file_hash: string; sheet: string; row_indices: number[]}};
  group: {label: string}; checks: {check_id: string; label: string}[]; units: Unit[]; cells: Cell[];
  basis: {basis_id: string; title: string; text: string; source_ref: string; page_no?: number | null; locator: {provider?: string}}[];
  basis_gap_details?: BasisGap[]; pairs: {pair_id: string; unit_a: string; unit_b: string; status_label: string; level_label: string; mechanism?: string; source?: string}[];
  completion: {technical_incomplete: boolean; item_split?: {column: string; accepted: number; discarded: number; reason: string | null}}; verdict?: string;
};
type FrozenRef = {file_id: string; file_hash: string; sheet: string; coordinate: string};
function cellExplanation(cell: Cell) {
  return cell.code === 'manual_required' && cell.code_label
    ? cell.explanation.replace(/^\s*【(?:待人工核对|需人工)】\s*/, '') : cell.explanation;
}
function sourceMatches(report: CheckRunnerReportValue, unit: Unit, frozenRefs?: Record<string, FrozenRef>) {
  const ref=report.binding.table_ref, source=unit.source;
  return ['file_id','file_hash','sheet'].every(k=>source[k as keyof typeof source]===ref[k as keyof typeof ref])
    && Number.isInteger(source.row) && ref.row_indices.includes(source.row!)
    && (!frozenRefs || Object.values(frozenRefs).some(r=>r.file_id===source.file_id && r.file_hash===source.file_hash
      && r.sheet===source.sheet && /^[A-Z]+[1-9][0-9]*$/.test(r.coordinate) && Number(r.coordinate.match(/\d+$/)?.[0])===source.row));
}
function gapText(gap: BasisGap) {
  return `${gap.module_label}：${gap.reason_label}${gap.reason_label==='其他原因' ? `（${gap.reason_code}）` : ''}`;
}

export function checkRunnerVisualRows(report: CheckRunnerReportValue, visualsByRef?: Map<string, CitationVisualRequest>) {
  // Invalid historical reports remain the responsibility of the existing
  // report error boundary; independent adopted sources can still be shown.
  if (!visualsByRef?.size || !Array.isArray(report.cells) || !Array.isArray(report.basis)
    || report.cells.some(cell => !cell || typeof cell !== 'object')
    || report.basis.some(basis => !basis || typeof basis !== 'object')) return new Map<Cell, CitationVisualRequest[]>();
  const seen = new Set<string>();
  const {shown: cells} = resultVisibility(report.cells, report.display);
  return new Map(cells.map(cell => [cell, report.basis.flatMap(b => {
    const visual = visualsByRef?.get(b.source_ref);
    if (!Array.isArray(cell.basis_ids) || !cell.basis_ids.includes(b.basis_id) || !visual || seen.has(visual.path)) return [];
    seen.add(visual.path);
    return [visual];
  })]));
}

export function CheckRunnerReport({report, frozenRefs, initialView = "report", onCorrection, visualsByRef}: {report: CheckRunnerReportValue; frozenRefs?: Record<string, FrozenRef>; initialView?: "report" | "checklist"; onCorrection?: () => void; visualsByRef?: Map<string, CitationVisualRequest>}) {
  const [selected,setSelected]=useState<string | null>(null);
  const checks=Object.fromEntries(report.checks.map(c=>[c.check_id,c.label]));
  const units=Object.fromEntries(report.units.map(u=>[u.unit_id,u]));
  const {shown: cells, counts} = resultVisibility(report.cells, report.display);
  const visualRows = checkRunnerVisualRows(report, visualsByRef);
  const notice = !report.result_completion?.can_claim_clear && !counts.issue && !counts.manual_required && !counts.not_checked ? "" : resultVisibilityNotice(counts, report.cells.length);
  function gaps(cell: Cell) {
    return (report.basis_gap_details || []).filter(g=>g.unit_id===cell.target_id || cell.unit_ids.includes(g.unit_id)
      || !units[cell.target_id]);
  }
  function sources(cell: Cell) {
    const ids=[...new Set([cell.target_id,...cell.unit_ids])];
    const originals=units[cell.target_id] ? ids.flatMap(id=>units[id] ? [units[id]] : []) : report.units;
    const visuals = visualRows.get(cell) || [];
    return <><details className="mt-2" open={visuals.length ? true : undefined}><summary className="cursor-pointer text-primary">查看出处</summary>
      {cell.gap==='source_unresolved' && <p>未能找到对应原文，请人工核对。</p>}
      {originals.map(unit=><div key={unit.unit_id}>{sourceMatches(report,unit,frozenRefs)
        ? <><p>{unit.source.sheet} · 第{unit.source.row}行{unit.source.item_index ? ` · 识别出的第 ${unit.source.item_index} 条` : ''}</p><blockquote className="whitespace-pre-wrap">{unit.text}</blockquote></>
        : <p>原表行未对上，需人工核对</p>}</div>)}
      {report.basis.filter(b=>cell.basis_ids.includes(b.basis_id)).map(b=><div key={b.basis_id} className="space-y-2">
        <p>{b.title}{b.page_no ? ` · 第${b.page_no}页` : ''}</p>
        <blockquote className="whitespace-pre-wrap">{b.text}</blockquote>
        {['skill_kb','hospital'].includes(b.locator.provider || '') && <Button size="sm" variant="outline" onClick={()=>setSelected(b.source_ref)}>查看更多原文</Button>}
      </div>)}
      {report.pairs.filter(p=>cell.pair_ids.includes(p.pair_id)).map(p=><div key={p.pair_id}>
        <p>{p.status_label} · {p.level_label}</p><blockquote className="whitespace-pre-wrap">{p.mechanism}</blockquote><p>{p.source}</p>
      </div>)}
    </details><CitationOriginalImages requests={visuals} /></>;
  }
  return <div className="space-y-4" data-testid="check-runner-report">
    <CheckCompletion value={report.result_completion} />
    {notice && <p role="status">{notice}</p>}
    <p>未见问题 {counts.no_concern || 0} 项 · 不适用/范围外 {(counts.not_applicable || 0) + (counts.out_of_scope || 0)} 项</p>
    {report.completion.technical_incomplete && <p role="status">部分检查未完成，请核对核查清单。</p>}
    {report.completion.item_split && <details><summary>条目识别详情</summary>
      <p>从「{report.completion.item_split.column}」识别出 {report.completion.item_split.accepted} 条，丢弃 {report.completion.item_split.discarded} 条。</p>
      {report.completion.item_split.reason && <p>{report.completion.item_split.reason === 'item_split_empty' ? '没有识别出可核对的条目，按原行继续检查。' : '条目识别没完成，按原行继续检查。'}</p>}
    </details>}
    <Tabs defaultValue={initialView}>
      <TabsList aria-label="结果视图"><TabsTrigger value="report">报告</TabsTrigger><TabsTrigger value="checklist">核查清单</TabsTrigger></TabsList>
      <TabsContent value="report" className="space-y-3">
        {!report.cells.length && <p>本组尚无应查格；请核对范围说明。</p>}
        {cells.map(cell=><article key={`${cell.check_id}:${cell.target_id}`} className="space-y-2 rounded-md border border-border p-3 text-sm">
          <h3 className="font-medium">{checks[cell.check_id]} · <span title={cell.target_label}>{shortLabel(cell.target_label)}</span> · {cell.code_label}</h3>
          <p className="whitespace-pre-wrap">{cellExplanation(cell)}</p>
          {cell.gap_label && <p>缺口：{cell.gap_label}</p>}{gaps(cell).map((g,i)=><p key={i}>{gapText(g)}</p>)}
          {sources(cell)}<ItemReviewControl path={`cells/${report.cells.indexOf(cell)}`}/>{onCorrection && <Button size="sm" variant="ghost" onClick={onCorrection}>这里不对</Button>}
        </article>)}
      </TabsContent>
      <TabsContent value="checklist"><Table>
        <TableHeader><TableRow>{['检查项','条目','结论','说明与缺口','出处'].map(label=><TableHead key={label}>{label}</TableHead>)}</TableRow></TableHeader>
        <TableBody>{cells.map(cell=><TableRow key={`${cell.check_id}:${cell.target_id}`}>
          <TableCell>{checks[cell.check_id]}</TableCell><TableCell title={cell.target_label}>{shortLabel(cell.target_label)}</TableCell><TableCell>{cell.code_label}</TableCell>
          <TableCell><p>{cellExplanation(cell)}</p>{onCorrection && <Button size="sm" variant="ghost" onClick={onCorrection}>这里不对</Button>}<p>{cell.gap_label}</p>{gaps(cell).map((g,i)=><p key={i}>{gapText(g)}</p>)}</TableCell><TableCell>{sources(cell)}<ItemReviewControl path={`cells/${report.cells.indexOf(cell)}`}/></TableCell>
        </TableRow>)}</TableBody>
      </Table></TabsContent>
    </Tabs>
    {selected && <KnowledgeSourcePreviewDialog open onOpenChange={open=>{if(!open)setSelected(null);}}
      owner={skillRunKnowledgeSourceOwner(report.binding.run_id)} sourceRef={selected}
      initialPage={report.basis.find(b=>b.source_ref===selected)?.page_no ?? undefined}
      docTitle={report.basis.find(b=>b.source_ref===selected)?.title}/>}
  </div>;
}

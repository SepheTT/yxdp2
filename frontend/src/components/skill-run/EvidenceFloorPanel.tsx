"use client";
import {ReportSources, type OriginalSource} from './ReportSources';

export type EvidenceBasis = Partial<OriginalSource> & {
  kind?: 'kb' | 'record'; source_ref?: string; document_id?: string;
  document_name?: string; page_no?: number | null; quote?: string;
  row?: number; column_name?: string; value?: unknown;
  encounter_id?: string; version_id?: string;
};
export type EvidenceFinding = {
  conclusion?: string; verdict?: string; reason?: string; basis?: EvidenceBasis[];
  gap_reasons?: string[]; review_reasons?: string[];
};
const reasons: Record<string, string> = {
  basis_missing: '没有可核对的依据。', source_text_required: '本项必须有资料原文，审核对象原文不能替代。',
  citation_rejected: '引用的资料或原文未在本次运行核实。', input_gap: '审核对象输入有缺口。',
  child_run_failed: '审核运行未成功。', conclusion_missing_or_ambiguous: '结论缺失或含义不明确。',
};
export function FindingEvidence({ finding }: { finding: EvidenceFinding }) {
  const explanations = finding.review_reasons || (finding.gap_reasons || []).map(r => reasons[r] || r);
  return <>
    {explanations.length > 0 ? <p className="text-sm text-warning-fg">需人工原因：{explanations.join(' ')}</p> : null}
    <details className="text-sm"><summary className="cursor-pointer">展开依据（{finding.basis?.length || 0}）</summary>
      {(finding.basis || []).map((b, i) => b.kind === 'record' && b.encounter_id && b.version_id
        ? <ReportSources key={i} encounterRef={{encounter_id:b.encounter_id, version_id:b.version_id}}
            sources={[{...b, source_ref:b.source_ref || '', excerpt:b.excerpt || b.quote || ''}]} />
        : <blockquote key={i} className="mt-2 border-l-2 pl-3">
        {b.kind === 'record' ? <><p>处方/病历/审核对象原文 · 原表第 {b.row} 行 · {b.column_name}</p><p className="whitespace-pre-wrap">{String(b.value ?? '')}</p></>
          : <><p>资料原文 · {b.document_name} {b.page_no ? `第${b.page_no}页` : '页码未提供'}</p><p className="whitespace-pre-wrap">{b.excerpt || b.quote}</p></>}
      </blockquote>)}
      {!finding.basis?.length ? <p>没有已核对依据。</p> : null}
    </details>
  </>;
}
export function EvidenceFloorPanel({ value }: { value: unknown }) {
  if (!value || typeof value !== 'object' || !('findings' in value) || !Array.isArray(value.findings)) return null;
  const manual = (value.findings as EvidenceFinding[]).filter(f => f.verdict === '需人工' || f.gap_reasons?.length);
  const verified = (value.findings as EvidenceFinding[]).filter(f => !manual.includes(f));
  return <>
    {verified.length ? <section className="space-y-3" aria-label="结论与依据">
      {verified.map((f, i) => <article key={i} className="rounded border p-3"><p>{f.verdict} · {f.conclusion || f.reason}</p><FindingEvidence finding={f} /></article>)}
    </section> : null}
    {manual.length ? <section className="space-y-3" aria-label="需人工核实">
    <h2 className="font-semibold">需人工核实</h2>
    {manual.map((f, i) => <article key={i} className="rounded border p-3">
      <p>待人工判断 · {f.conclusion || f.reason}</p><FindingEvidence finding={f} />
    </article>)}
  </section> : null}</>;
}

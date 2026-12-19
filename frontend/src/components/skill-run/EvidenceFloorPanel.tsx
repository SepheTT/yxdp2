"use client";
import {ResultExcerptMarkdown} from '@/components/result-view/ResultExcerptMarkdown';
import {evidenceFloorMarkdown, resultEvidencePositions} from '@/lib/result-markdown';
import {CitationOriginalImages, type CitationVisualRequest} from '@/components/chat/CitationOriginalImages';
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
function partitionFindings(value: unknown): {manual: EvidenceFinding[]; verified: EvidenceFinding[]} {
  const findings = value && typeof value === 'object' && 'findings' in value && Array.isArray(value.findings)
    ? value.findings.filter((finding): finding is EvidenceFinding => !!finding && typeof finding === 'object') : [];
  const manual = findings.filter(f => f.verdict === '需人工' || f.gap_reasons?.length);
  return {manual, verified: findings.filter(f => !manual.includes(f))};
}

export function evidenceFloorVisualRefs(value: unknown, compact: boolean) {
  const {manual, verified} = partitionFindings(value);
  return [...verified, ...(compact ? [] : manual)].flatMap(f => (f.basis || []).map(b => b.source_ref));
}
const reasons: Record<string, string> = {
  basis_missing: '没有可核对的依据。', source_text_required: '本项必须有资料原文，审核对象原文不能替代。',
  citation_rejected: '部分引用没能对照原文核实。', input_gap: '审核对象输入有缺口。',
  child_run_failed: '审核运行未成功。', conclusion_missing_or_ambiguous: '结论缺失或含义不明确。',
};
export function FindingEvidence({ finding, grouped = false, label = '展开依据', visuals = [] }: {
  finding: EvidenceFinding; grouped?: boolean; label?: string; visuals?: CitationVisualRequest[];
}) {
  const explanations = finding.review_reasons || (finding.gap_reasons || []).map(r => reasons[r] || r);
  return <>
    {!grouped && explanations.length > 0 ? <p className="text-sm text-warning-fg">需人工原因：{explanations.join(' ')}</p> : null}
    <details className="text-sm"><summary className="cursor-pointer">{label}（{finding.basis?.length || 0}）</summary>
      {(finding.basis || []).map((b, i) => b.kind === 'record' && b.encounter_id && b.version_id
        ? <ReportSources key={i} encounterRef={{encounter_id:b.encounter_id, version_id:b.version_id}}
            sources={[{...b, source_ref:b.source_ref || '', excerpt:b.excerpt || b.quote || ''}]} />
        : <blockquote key={i} className="mt-2 border-l-2 pl-3">
        {b.kind === 'record' ? <><p>处方/病历/审核对象原文 · 原表第 {b.row} 行 · {b.column_name}</p><p className="whitespace-pre-wrap">{String(b.value ?? '')}</p></>
          : <><p>资料原文 · {b.document_name} {b.page_no ? `第${b.page_no}页` : '页码未提供'}</p><ResultExcerptMarkdown text={b.excerpt || b.quote || ''} /></>}
      </blockquote>)}
      {!finding.basis?.length ? <p>没有已核对依据。</p> : null}
    </details>
    <CitationOriginalImages requests={visuals} />
  </>;
}
export function EvidenceFloorPanel({ value, compact = false, body = '', visualsByRef }: { value: unknown; compact?: boolean; body?: string; visualsByRef?: Map<string, CitationVisualRequest> }) {
  if (!value || typeof value !== 'object' || !('findings' in value) || !Array.isArray(value.findings)) return null;
  const {manual, verified} = partitionFindings(value);
  const findPosition = resultEvidencePositions(body);
  const covered = new Map<string, {finding: EvidenceFinding; label: string}[]>();
  const separate = verified.filter(finding => {
    const position = findPosition(finding.conclusion || finding.reason || '');
    if (!position) return true;
    const list = covered.get(position.group) || [];
    list.push({finding, label:position.label});
    covered.set(position.group, list);
    return false;
  });
  const seen = new Set<string>();
  const visuals = new Map<EvidenceFinding, CitationVisualRequest[]>();
  for (const finding of [...verified, ...(compact ? [] : manual)]) {
    const requests = [];
    for (const basis of finding.basis || []) {
      const ref = basis.source_ref || '';
      const request = visualsByRef?.get(ref);
      if (!request || seen.has(ref)) continue;
      seen.add(ref);
      requests.push(request);
    }
    visuals.set(finding, requests);
  }
  const causes = new Map<string, number[]>();
  manual.forEach((finding, index) => {
    for (const reason of new Set(finding.review_reasons || (finding.gap_reasons || []).map(code =>
      reasons[code] || "请结合原文核对。"))) {
      causes.set(reason, [...(causes.get(reason) || []), index + 1]);
    }
  });
  return <>
    {verified.length ? <section className="space-y-3" aria-label="结论与依据">
      {[...covered].map(([group, entries]) => <details key={group} open={entries.some(({finding}) => !!visuals.get(finding)?.length) || undefined}>
        <summary className="cursor-pointer text-primary">查看{group}出处（{entries.length} 项）</summary>
        <ul>{entries.map(({finding,label}, i) => <li key={i}><FindingEvidence finding={finding} label={label} visuals={visuals.get(finding)} /></li>)}</ul>
      </details>)}
      {separate.map((f, i) => <article key={i} className="rounded border p-3">
        <p className="text-xs text-muted-foreground">{f.verdict}</p>
        <ResultExcerptMarkdown text={evidenceFloorMarkdown(f.conclusion || f.reason || '')} /><FindingEvidence finding={f} visuals={visuals.get(f)} />
      </article>)}
    </section> : null}
    {manual.length && !compact ? <section aria-label="需人工核实"><details className="space-y-3" open={manual.some(f => !!visuals.get(f)?.length) || undefined}>
      <summary className="cursor-pointer text-primary">查看待核内容</summary>
      {[...causes].map(([reason, indices]) => <p key={reason}>{reason}（第 {indices.join("、")} 处）</p>)}
      {manual.map((f, i) => <article key={i} className="rounded border p-3">
        <span className="text-warning-fg">第 {i + 1} 处 · 待核</span>
        {!f.gap_reasons?.includes("citation_rejected") && <ResultExcerptMarkdown
          text={evidenceFloorMarkdown(f.conclusion || f.reason || "")} />}
        <FindingEvidence finding={f} grouped visuals={visuals.get(f)} />
      </article>)}
    </details></section> : null}</>;
}

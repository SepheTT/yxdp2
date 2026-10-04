"use client";
import { useCallback, useEffect, useState } from 'react';
import { Button } from '@/components/ui/button';
import { getTableReviewSummary, continueBatchCheck, cancelSkillRun, downloadTableReview } from '@/lib/api';
import { downloadBlob } from '@/lib/artifact-export';
import { tableCountLabels, type TableSummary, type TableGroup } from './table-review-types';

const costLabels: Record<string, string> = { logical_calls: '逻辑判断次数', http_attempts: 'HTTP尝试次数', prompt_tokens: '输入token', completion_tokens: '输出token', duration_ms: '耗时ms', model_duration_ms: '模型耗时ms', retrieval_duration_ms: '检索耗时ms' };

function Groups({ title, groups }: { title: string; groups: TableGroup[] }) {
  return <div className="overflow-x-auto"><h3 className="font-medium">{title}</h3><table className="w-full text-sm"><thead><tr>
    {['分组', '处方', 'PPI处方', '合理', '不合理', '需人工', '技术失败', '待处理', '无PPI跳过'].map((v) => <th key={v} className="p-2 text-left">{v}</th>)}</tr></thead>
    <tbody>{groups.map((g) => <tr key={g.label}><td className="p-2">{g.label}</td>{(['total', 'ppi_prescriptions', '合理', '不合理', '需人工', 'technical_failures', 'pending', 'skipped'] as const).map((k) => <td key={k} className="p-2">{g[k]}</td>)}</tr>)}</tbody></table></div>;
}
export function TableReviewSummary({ runId }: { runId: string }) {
  const [summary, setSummary] = useState<TableSummary | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const refresh = useCallback(async () => {
    setError('');
    try { setSummary(await getTableReviewSummary(runId)); }
    catch { setSummary(null); setError('无法读取处方结果，请核对当前文件、指南和运行访问权限。'); }
  }, [runId]);
  useEffect(() => { setSummary(null); void refresh(); }, [refresh]);
  useEffect(() => { if (!summary || !['queued', 'running'].includes(summary.status)) return;
    const timer = setInterval(() => void refresh(), 5000); return () => clearInterval(timer);
  }, [summary?.status, refresh]);
  async function action(kind: 'continue' | 'export' | 'stop') {
    setBusy(true); setError('');
    try { if (kind === 'stop') { await cancelSkillRun(runId); await refresh(); }
      else if (kind === 'continue') { await continueBatchCheck(runId); await refresh(); }
      else downloadBlob(await downloadTableReview(runId), 'PPI处方点评.xlsx'); }
    catch { setSummary(null); setError('操作未完成，请刷新并核对权限、来源冻结状态、剩余预算和重试次数。'); }
    finally { setBusy(false); }
  }
  return <section className="space-y-4" data-testid="table-review-summary">
    <div className="flex flex-wrap gap-2"><h2 className="mr-auto font-semibold">PPI处方点评结果</h2>
      <Button variant="outline" disabled={busy} onClick={() => void refresh()}>刷新结果</Button>
      {summary && ['queued', 'running'].includes(summary.status) ? <Button variant="outline" disabled={busy} onClick={() => void action('stop')}>停止点评</Button> : null}
      <Button variant="outline" disabled={busy || !summary || !summary.unfinished || ['queued', 'running'].includes(summary.status)} onClick={() => void action('continue')}>继续点评</Button>
      <Button variant="outline" disabled={busy || !summary} onClick={() => void action('export')}>下载 Excel</Button></div>
    {error ? <p role="alert" className="text-destructive">{error}</p> : null}
    {!summary && !error ? <p role="status">正在读取已保存结果…</p> : null}
    {summary ? <>
      <p>{Object.entries(tableCountLabels).map(([k, v]) => `${v} ${summary.counts[k]}`).join(' · ')}</p>
      <p className="text-sm text-muted-foreground">三态为模型初评，待药师审核。技术失败单列。继续只处理失败或未运行项，已保存结果保留。页面与Excel使用同一汇总投影。</p>
      <p className="text-sm">问题类型按受影响处方去重（含需人工），不同类型不可相加当总处方数。</p>
      <div>{summary.by_issue_type.map((g) => <p key={g.key}>{g.label}：{g.prescriptions} 张</p>)}</div>
      <Groups title="按科室" groups={summary.by_department} /><Groups title="按医生工号（原表值）" groups={summary.by_doctor} />
      {summary.items.map((item) => <details key={item.item_index} className="rounded-md border p-4">
        <summary>{item.item_index + 1}. 处方 {item.fields.prescription_id} · {tableCountLabels[item.status] || item.status}</summary>
        <p>科室：{item.fields.department || '未提供'} · 医生工号：{item.fields.doctor_id || '未提供'} · 诊断：{item.fields.diagnoses || '未提供'}</p>
        {item.error_code ? <p>技术失败：{item.error_code}</p> : null}
        {item.gaps.map((g, i) => <p key={i}>结构缺口：{g.reason}</p>)}
        {item.medications.map((m) => <p key={m.row} className="text-sm">原行{m.row}：{m.fields.raw_name} · {m.fields.specification} · 数量 {m.fields.quantity} · {m.fields.dose} · {m.fields.frequency} · {m.fields.route} · 供药天数 {m.supply_days.days || `缺口：${m.supply_days.reason}`}</p>)}
        <p className="text-xs">尝试 {item.attempt} 次 · {Object.entries(item.cost).map(([k, v]) => `${costLabels[k] || k}: ${v ?? '未知'}`).join(' · ')}</p>
        {item.checks.map((c) => <article key={c.check_key} className="space-y-2 border-t py-3 text-sm">
          <p className="font-medium">{c.title || c.issue_type} · {c.verdict} · {c.assessability}</p><p className="whitespace-pre-wrap">理由：{c.reason}</p><p>建议动作：{c.recommendation}</p>
          {c.gap_reasons.length ? <p>缺口：{c.gap_reasons.join('；')}</p> : null}
          {c.basis.map((b, i) => <blockquote key={`${b.source_ref}-${i}`} className="whitespace-pre-wrap border-l-2 pl-3"><p>{b.document_name} 第{b.page_no}页</p><p>{b.quote}</p><p className="break-all text-xs text-muted-foreground">{b.document_id} · {b.source_ref}</p></blockquote>)}
        </article>)}
      </details>)}
    </> : null}
  </section>;
}

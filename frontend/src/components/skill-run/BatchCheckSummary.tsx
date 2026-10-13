"use client";
import { useCallback, useEffect, useState } from 'react';
import { ReportSources } from "./ReportSources";
import { ReportNotes } from "./ReportNotes";
import Link from 'next/link';
import { useAuth, canExecuteOwnedRun } from '@/lib/auth-context';
import { Button } from '@/components/ui/button';
import { getBatchCheckSummary, continueBatchCheck, downloadBatchCheck } from '@/lib/api';
import { downloadBlob } from '@/lib/artifact-export';
import { type BatchSummary, batchStatusLabel, verificationLabel } from './batch-check-types';

export function BatchCheckSummary({ runId }: { runId: string }) {
  const { user } = useAuth();
  const [summary, setSummary] = useState<BatchSummary | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const refresh = useCallback(async () => {
    // Drop the old details before each live authorization check.
    setSummary(null); setError('');
    try { setSummary(await getBatchCheckSummary(runId)); }
    catch { setError('无法读取批次详情，请核对当前病历访问权限。'); }
  }, [runId]);
  useEffect(() => { void refresh(); }, [refresh]);
  const canExecute = canExecuteOwnedRun(user, summary?.owner_user_id);
  const readOnlyReason = '你没有此批次的执行权限，只能查看和下载。';
  async function action(kind: 'continue' | 'export') {
    if (busy || (kind === 'continue' && !canExecute)) return;
    setBusy(true); setError('');
    try {
      if (kind === 'continue') { await continueBatchCheck(runId); await refresh(); }
      else downloadBlob(await downloadBatchCheck(runId), '批量检查.xlsx');
    } catch { setSummary(null); setError(kind === 'continue' ? '继续检查没成功，请刷新结果，确认当前账号有操作权限后重试。' : '下载 Excel 没成功，请稍后重试，或联系管理员核对下载权限。'); }
    finally { setBusy(false); }
  }
  return <section className="space-y-4" data-testid="batch-check-summary">
    <div className="flex flex-wrap items-center gap-2"><h2 className="mr-auto text-base font-semibold">批量检查</h2>
      <Button variant="outline" disabled={busy} onClick={() => { setBusy(true); void refresh().finally(() => setBusy(false)); }}>刷新结果</Button>
      <Button variant="outline" disabled={busy || !summary || !canExecute} title={!canExecute ? readOnlyReason : undefined} onClick={() => void action('continue')}>继续检查</Button>
      <Button variant="outline" disabled={busy || !summary} onClick={() => void action('export')}>下载 Excel</Button></div>
    {summary && !canExecute ? <p className="text-sm text-muted-foreground">{readOnlyReason}</p> : null}
    {error ? <p role="alert" className="text-destructive">{error}</p> : null}
    {!summary && !error ? <p role="status">正在读取批次…</p> : null}
    {summary ? <>
      <p className="text-sm">共 {summary.counts.total} 份 · {Object.entries(batchStatusLabel).map(([key, label]) => `${label} ${summary.counts[key] ?? 0}`).join(' · ')}</p>
      <p className="text-sm text-muted-foreground">无相关用药/不适用：用药范围已确定、材料全部交付、台账全部不适用且无问题，检查已完成，无需继续检查。未完成检查：材料未交付或未形成检查结论。执行成功仅表示报告已保存。</p>
      <p className="text-sm">问题提示 {summary.counts.issue_count} · 已阻断 {summary.counts.blocked_issue_count} · 已知未检查条目 {summary.counts.not_checked_count} · 需人工确认药物类别 {summary.counts.class_confirmation_count ?? 0} · 台账不适用 {summary.counts.ledger_not_applicable} 份 · 问题数未知 {summary.counts.counts_unknown} 份</p>
      <p className="text-sm text-muted-foreground">{summary.unfinished ? '批次尚未完成，可刷新复看已保存报告。' : '报告已保存。'}继续仅处理失败或未运行项，已成功保存的部分完成、未完成检查报告也不会重跑。临床结论待药师审核。</p>
      <h3 className="text-base font-semibold">逐份检查结果</h3>
      {summary.items.map((item) => <article key={item.item_index} className="space-y-3 rounded-md border border-border p-4">
        <div className="flex flex-wrap gap-2"><h3 className="font-medium">{item.item_index + 1}. {item.record_label}</h3>
          <span>{batchStatusLabel[item.status]}</span>
          {item.execution_status === 'running' ? <span>正在执行</span> : null}
          {item.report_url ? <Link className="ml-auto text-primary underline" href={item.report_url}>查看子报告</Link> : null}</div>
        <p title={`就诊 ${item.encounter_id} · 固定版本 ${item.version_id}`} className="text-xs text-muted-foreground">使用固定病历版本</p>
        {item.completion ? <p>检查组合：已交代 {item.completion.addressed_pairs}/{item.completion.expected_pairs} · 已核对 {item.completion.resolved_pairs} · 需人工 {item.manual_required_pairs} · 范围外 {item.out_of_scope_pairs} · 宿主补缺 {item.completion.host_missing_pairs}</p> : null}
        {item.check_items?.map(row => <div key={`${row.object_id}:${row.check_id}`} className="text-sm"><p>{row.object_name} · {row.check_label}：{row.conclusion}</p>{row.proposed_conclusion && <p>待核原判断：{row.proposed_conclusion}</p>}<p>原因：{row.reason}</p><p>建议动作：{row.recommendation}</p></div>)}
        {item.safe_reason ? <p>{item.safe_reason}</p> : null}
        <p className="text-sm">问题提示：{item.issue_count ?? '未知'} · 已阻断：{item.blocked_issue_count ?? '未知'} · 未检查：{item.ledger_status === 'not_applicable' ? '不适用' : item.not_checked_count ?? '未知'} · 需人工确认药物类别：{item.class_confirmation_count ?? '未知'}</p>
        {item.expected_complete === false ? <p>范围未全确定</p> : null}
        {item.report_url ? <p className="text-xs text-muted-foreground">台账：{verificationLabel(item.ledger_status)} · 病历引用：{verificationLabel(item.record_evidence_status)} · 依据：{verificationLabel(item.basis_status)} · {verificationLabel(item.clinical_review_status)}</p> : null}
        {item.issues.map((issue) => <div key={issue.issue_id} className="space-y-1 border-t border-border pt-3 text-sm">
          <p className="font-medium">问题 {item.issues.indexOf(issue) + 1} · {verificationLabel(issue.record_evidence_status)} · 依据 {verificationLabel(issue.basis_status)}</p>
          {issue.record_evidence_status === 'blocked' ? <p className="text-muted-foreground">此项已阻断，以下为保存的未通过核实的提示。</p> : null}
          {([['problem', '问题点'], ['trigger', '触发条件'], ['reasoning', '推理链路'], ['recommendation', '建议动作']] as const).map(([key, label]) =>
            <p className="whitespace-pre-wrap break-words" key={key}>{label}：{issue[key]}</p>)}
          <ReportSources sources={issue.original_sources || []} encounterRef={item} />
        </div>)}
        <ReportNotes notes={item.summary_notes} collapsible />
      </article>)}
    </> : null}
  </section>;
}

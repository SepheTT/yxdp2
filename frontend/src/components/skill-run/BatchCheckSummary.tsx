"use client";
import {CheckCompletion} from "./CheckCompletion";
import {resultVisibility} from "@/lib/result-visibility";
import { useCallback, useEffect, useState } from 'react';
import { ReportSources } from "./ReportSources";
import { ReportNotes } from "./ReportNotes";
import Link from 'next/link';
import { useAuth, canExecuteOwnedRun } from '@/lib/auth-context';
import { Button } from '@/components/ui/button';
import { getBatchCheckSummary, continueBatchCheck, downloadBatchCheck, downloadResultView } from '@/lib/api';
import { BatchResultTable } from '@/components/result-view/BatchResultTable';
import { downloadBlob } from '@/lib/artifact-export';
import { type BatchItem, type BatchSummary, batchStatusLabel, verificationLabel } from './batch-check-types';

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
      if (kind === 'continue' && summary?.can_continue === false) return;
      if (kind === 'continue') { await continueBatchCheck(runId); await refresh(); }
      else {
        // Author-shaped results export the author's columns; older results keep their own workbook.
        const author = await downloadResultView(runId).catch(() => null);
        if (author) downloadBlob(author, author.downloadFilename || '批量检查.xlsx');
        else downloadBlob(await downloadBatchCheck(runId), '批量检查.xlsx');
      }
    } catch { setSummary(null); setError(kind === 'continue' ? '继续检查没成功，请刷新结果，确认当前账号有操作权限后重试。' : '下载 Excel 没成功，请稍后重试，或联系管理员核对下载权限。'); }
    finally { setBusy(false); }
  }
  return <section className="space-y-4" data-testid="batch-check-summary">
    <div className="flex flex-wrap items-center gap-2"><h2 className="mr-auto text-base font-semibold">批量检查</h2>
      <Button variant="outline" disabled={busy} onClick={() => { setBusy(true); void refresh().finally(() => setBusy(false)); }}>刷新结果</Button>
      <Button variant="outline" disabled={busy || !summary || !canExecute || summary.can_continue === false} title={!canExecute ? readOnlyReason : undefined} onClick={() => void action('continue')}>继续检查</Button>
      <Button variant="outline" disabled={busy || !summary} onClick={() => void action('export')}>下载 Excel</Button></div>
    {summary && !canExecute ? <p className="text-sm text-muted-foreground">{readOnlyReason}</p> : null}
    {error ? <p role="alert" className="text-destructive">{error}</p> : null}
    {!summary && !error ? <p role="status">正在读取批次…</p> : null}
    {summary ? <>
      {summary.completion_counts && <p role="status">{summary.completion_counts.label}</p>}
      <p className="text-sm text-muted-foreground">{summary.unfinished ? '批次尚未完成，已保存的结果先显示。' : '报告已保存。'}继续检查只处理失败或未运行的病历，已保存的报告不会重跑。临床结论待药师审核。</p>
      {summary.can_continue === false && (summary.completion_counts?.incomplete || summary.completion_counts?.coverage_unknown) ? <p>已保存的未完成或覆盖待核对报告不会自动补跑。请查看各份原因，补资料、人工核对，或从技能运行页重新发起检查。</p> : null}
      <BatchResultTable runId={runId} refreshKey={summary}
        legacyDetail={row => { const item = summary.items.find(i => i.item_index === row.item_index);
          return item ? <RecordItemReport item={item} /> : <p role="status">这一份还没有结果。</p>; }} />
    </> : null}
  </section>;
}

function RecordItemReport({ item }: { item: BatchItem }) {
  return <article className="space-y-3">
        <div className="flex flex-wrap gap-2"><h3 className="font-medium">{item.item_index + 1}. {item.record_label}</h3>
          <span>{item.result_completion?.label || batchStatusLabel[item.status]}</span>
          {item.execution_status === 'running' ? <span>正在执行</span> : null}
          {item.report_url ? <Link className="ml-auto text-primary underline" href={item.report_url}>查看子报告</Link> : null}</div>
        <p title={`就诊 ${item.encounter_id} · 固定版本 ${item.version_id}`} className="text-xs text-muted-foreground">使用固定病历版本</p>
        <CheckCompletion value={item.result_completion} />
        {item.safe_reason ? <p>{item.safe_reason}</p> : null}
        <p className="text-sm">问题提示：{item.issue_count ?? '未知'} · 已阻断：{item.blocked_issue_count ?? '未知'} · 未检查：{item.ledger_status === 'not_applicable' ? '不适用' : item.not_checked_count ?? '未知'} · 需人工确认药物类别：{item.class_confirmation_count ?? '未知'}</p>
        {item.expected_complete === false ? <p>范围未全确定</p> : null}
        {item.report_url ? <p className="text-xs text-muted-foreground">台账：{verificationLabel(item.ledger_status)} · 病历引用：{verificationLabel(item.record_evidence_status)} · 依据：{verificationLabel(item.basis_status)} · {verificationLabel(item.clinical_review_status)}</p> : null}
        {resultVisibility(item.issues, undefined, issue => issue.evidence_floor_verdict === '需人工' || issue.record_evidence_status === 'blocked' ? 'manual_required' : 'issue').shown.map((issue) => <div key={issue.issue_id} className="space-y-1 border-t border-border pt-3 text-sm">
          <p className="font-medium">{issue.evidence_floor_verdict === "需人工" ? "待人工核对 · " : ""}问题 {item.issues.indexOf(issue) + 1} · {verificationLabel(issue.record_evidence_status)} · 依据 {verificationLabel(issue.basis_status)}</p>
          {issue.record_evidence_status === 'blocked' ? <p className="text-muted-foreground">此项已阻断，以下为保存的未通过核实的提示。</p> : null}
          {([['problem', '问题点'], ['trigger', '触发条件'], ['reasoning', '推理链路'], ['recommendation', '建议动作']] as const).map(([key, label]) =>
            <p className="whitespace-pre-wrap break-words" key={key}>{label}：{issue[key]}</p>)}
          <ReportSources sources={issue.original_sources || []} encounterRef={item} />
        </div>)}
        <ReportNotes notes={item.summary_notes} collapsible />
  </article>;
}

"use client";

import { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { isTerminalSkillRunStatus } from './skillRunStatus';
import { batchReportCompletionMessage, type BatchCompletionSummary } from './batchCompletionCopy';
import { getBatchReport, regenerateBatchReport, confirmBatchReport, downloadChatArtifact, type BatchReport } from '@/lib/api';

const recordsUnavailable = '部分病历无法查看，不能生成或下载整批汇总。你仍可查看有权限的单份结果。';

export function BatchReportCard({ runId, runStatus, canContinue, batchSummary, onDownloadDetails, onConfirmed }: {
  runId: string; runStatus?: string; canContinue?: boolean; batchSummary?: BatchCompletionSummary; onDownloadDetails?: () => Promise<void>; onConfirmed?: () => void;
}) {
  const [report, setReport] = useState<BatchReport | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const checking = runStatus === 'running' || runStatus === 'queued';
  const ended = isTerminalSkillRunStatus(runStatus);
  const current = useRef(runId); current.current = runId;
  const refresh = useCallback(async () => {
    try {
      const next = await getBatchReport(runId);
      if (current.current === runId) { setReport(next); setError(''); }
      return next;
    } catch (error) {
      if (current.current === runId) {
        setReport(null);
        const code = (error as {error_code?: string})?.error_code;
        setError(code === 'batch_report_records_unavailable' ? recordsUnavailable
          : code === 'batch_report_table_unavailable' ? '当前账号无法查看这批检查的原表，因此无法生成或下载整批汇总。你仍可查看有权限的单份结果。'
          : code === 'batch_report_table_missing' ? '找不到这批检查的原表。请联系管理员恢复原表后再生成汇总。'
          : checking && code === 'batch_report_not_batch' ? '' : '读取汇总报告状态失败，请刷新结果重试。');
      }
    }
  }, [runId, checking]);
  useEffect(() => { setReport(null); setError(''); setBusy(false); void refresh(); }, [refresh, runStatus]);
  const generating = report?.status === 'pending' || report?.status === 'running';
  const firstGeneration = report?.failure_code === 'not_requested';
  const completionMessage = batchSummary ? batchReportCompletionMessage(batchSummary, canContinue) : null;
  useEffect(() => {
    if (!generating && !(report?.status === 'waiting' && !ended) && !(checking && !report)) return;
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => window.clearInterval(timer);
  }, [generating, report?.status, checking, ended, report, refresh]);
  async function generate() {
    if (busy || generating || !report?.can_generate) return;
    setBusy(true); setError('');
    try { const next = await regenerateBatchReport(runId); if (current.current === runId) setReport(next); }
    catch { if (current.current === runId) setError('生成报告没成功，请稍后重试。'); }
    finally { if (current.current === runId) setBusy(false); }
  }
  async function download(kind: 'docx' | 'xlsx' | 'details') {
    setBusy(true); setError('');
    try {
      if (kind === 'details') {
        await onDownloadDetails?.();
        return;
      }
      const latest = await refresh();
      if (current.current !== runId || !latest || latest.status !== 'done') return;
      const path = kind === 'docx' ? latest.docx_path : latest.xlsx_path;
      if (path) await downloadChatArtifact(runId, path, kind === 'docx' ? '汇总报告.docx' : '汇总明细.xlsx');
    } catch {
      if (current.current === runId) setError('下载失败，请核对源资料查看权限后重试。');
    } finally {
      if (current.current === runId) setBusy(false);
    }
  }
  if (report?.status === 'not_supported') return onDownloadDetails
    ? <div className="space-y-2"><Button variant="outline" disabled={busy} onClick={() => void download('details')}>导出全部明细 Excel</Button>{error && <p role="alert">{error}</p>}</div>
    : null;
  return <section className="space-y-3 rounded-md border border-faint p-4" aria-label="汇总报告">
    <h3 className="font-semibold">汇总报告</h3>
    {report?.delivery_scope && <dl className="space-y-1 text-xs text-muted-foreground">
      <div><dt className="inline font-medium">检查完成情况：</dt><dd className="inline">{report.delivery_scope.check}</dd></div>
      <div><dt className="inline font-medium">汇总完整性：</dt><dd className="inline">{report.delivery_scope.summary}</dd></div>
      <div><dt className="inline font-medium">引用核验限制：</dt><dd className="inline">{report.delivery_scope.verification}</dd></div>
    </dl>}
    {!report && !error ? <p role="status">{checking ? '逐项检查进行中，结束后生成汇总报告。' : '正在读取…'}</p> : null}
    {generating ? <p role="status">生成中，完成后可下载。</p> : null}
    {report?.status === 'waiting' ? <p role="status">{ended
      ? completionMessage || (canContinue ? '批量已结束，未生成汇总报告。可补跑未完成的，再生成汇总。'
        : '批量已结束，未生成汇总报告。请查看每份结果中的未完成原因。')
      : '批量跑完后自动生成。'}</p> : null}
    {firstGeneration ? <p role="status">{report.can_generate ? '尚未生成汇总报告' : '尚未生成汇总报告。请联系发起这批检查的人生成。'}</p> : null}
    {report?.status === 'done' && <p role="status">已生成{typeof report.row_count === 'number' ? ` · ${report.row_count} 个对象` : ''}</p>}
    {report?.status === 'failed' && !firstGeneration ? <p role="alert">{report.failure_code === 'batch_report_children_running'
      ? completionMessage || '生成汇总时还有检查未结束，请刷新结果确认后重新生成汇总报告。'
      : !report.can_generate && report.failure_code === 'batch_report_stale'
        ? '这份汇总需要重新生成。请联系发起这批检查的人重新生成。'
        : report.reason || '汇总报告生成失败'}</p> : null}
    {error ? <p role="alert">{error}</p> : null}
    <div className="flex flex-wrap gap-2">
      {report?.status === 'done' && report.can_confirm && <Button disabled={busy || report.confirmed} onClick={() => void (async () => {
        setBusy(true); setError('');
        try { const next = await confirmBatchReport(runId); if (current.current === runId) { setReport(next); onConfirmed?.(); } }
        catch {
          const reason = '报告或明细已变化，请重新生成后核对。';
          if (current.current !== runId) return;
          await refresh();
          if (current.current === runId) setError(reason);
        }
        finally { if (current.current === runId) setBusy(false); }
      })()}>{report.confirmed ? '已核对汇总与明细一致' : '我已核对汇总与明细一致'}</Button>}
      {report?.status === 'done' && report.docx_path && <Button variant="outline" disabled={busy} onClick={() => void download('docx')}>下载汇总 Word</Button>}
      {report?.status === 'done' && report.xlsx_path
        ? <Button variant="outline" disabled={busy} onClick={() => void download('xlsx')}>导出全部明细 Excel</Button>
        : onDownloadDetails && error !== recordsUnavailable && <Button variant="outline" disabled={busy} onClick={() => void download('details')}>导出全部明细 Excel</Button>}
      {report?.can_generate && <Button variant="outline" disabled={busy || generating}
        onClick={() => void generate()}>{firstGeneration ? '生成汇总报告' : '重新生成汇总报告'}</Button>}
    </div>
    {report?.status === 'done' && report.word_truncated && report.xlsx_path
      && <p className="text-sm text-muted-foreground">Word 只列出部分条目，完整内容见明细 Excel。</p>}
  </section>;
}

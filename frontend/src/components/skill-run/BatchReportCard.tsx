"use client";
import {RuntimeLimitNotice} from './RuntimeLimitNotice';
import Link from 'next/link';

import { useCallback, useEffect, useId, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { downloadBlob } from '@/lib/artifact-export';
import { isTerminalSkillRunStatus } from './skillRunStatus';
import { batchReportCompletionMessage, type BatchCompletionSummary } from './batchCompletionCopy';
import { getBatchReport, regenerateBatchReport, confirmBatchReport, downloadChatArtifact, downloadResultView, type BatchReport } from '@/lib/api';

function authorReportStatus(report: BatchReport) {
  const facts = report.delivery_facts;
  const gaps = [
    facts?.check === 'incomplete' ? '部分结果还没查完' : facts?.check === 'unknown' && '检查范围还未确认',
    facts?.summary === 'incomplete' ? '汇总内容未整理全' : facts?.summary === 'unknown' && '汇总是否齐全还未确认',
    facts?.verification === 'needs_review' ? '部分对象的引用仍需核对'
      : facts?.verification !== 'verified' && '请到逐份结果核对引用',
  ].filter(Boolean);
  if (gaps.length) return `汇总已生成，${gaps.join('，')}。`;
  return '汇总已生成。';
}

function AuthorReportDetails({ runId }: { runId: string }) {
  const [report, setReport] = useState<BatchReport | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    void getBatchReport(runId, true).then(value => {
      if (active) setReport(value);
    }).catch(() => {
      if (active) setFailed(true);
    });
    return () => { active = false; };
  }, [runId]);

  if (failed) return <p role="alert">无法读取汇总详情，请核对资料访问权限后重试。</p>;
  if (!report) return <p role="status">正在核对可查看的详情…</p>;
  if (report.status !== 'done' || report.report_kind !== 'author') return <p>汇总报告已更新，请刷新结果后重试。</p>;
  return <>
    {report.delivery_details?.length ? <ul className="space-y-2">
      {report.delivery_details.map(item => <li key={item.item_index}>
        {item.child_run_id ? <Link className="underline" href={`/skill-runs/${encodeURIComponent(item.child_run_id)}`}>{item.label}</Link>
          : <><strong>{item.label}</strong>{(item.check || item.verification) && <p>{[item.check, item.verification].filter(Boolean).join(' ')}</p>}</>}
      </li>)}
    </ul> : <p>没有可查看的逐份详情。</p>}
    <p>人工修改结果后，请重新生成汇总报告。</p>
  </>;
}

function AuthorReportDisclosure({ runId }: { runId: string }) {
  const [open, setOpen] = useState(false);
  const id = useId();
  return <div className="space-y-2 text-sm text-muted-foreground">
    <button type="button" className="text-primary underline" aria-expanded={open} aria-controls={id} onClick={() => setOpen(value => !value)}>
      查看详情
    </button>
    <div id={id} hidden={!open}>{open && <AuthorReportDetails runId={runId} />}</div>
  </div>;
}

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
        setReport(prior => prior?.report_kind === 'blueprint' ? null : prior);
        setError(checking && (error as {error_code?:string})?.error_code === 'batch_report_not_batch' ? '' : '读取汇总报告状态失败，请刷新结果重试。');
      }
    }
  }, [runId, checking]);
  useEffect(() => { setReport(null); setError(''); setBusy(false); void refresh(); }, [refresh, runStatus]);
  const generating = report?.status === 'pending' || report?.status === 'running';
  const checkItems = report?.report_kind === 'check_items';
  const blueprint = report?.report_kind === 'blueprint';
  const authorReport = report?.report_kind === 'author';
  const firstGeneration = (checkItems || blueprint) && report?.failure_code === 'not_requested';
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
  async function download(kind: 'docx' | 'xlsx' | 'snapshot') {
    setBusy(true); setError('');
    try {
      if (kind === 'xlsx' && !blueprint) {
        if (onDownloadDetails) await onDownloadDetails();
        else {
          const blob = await downloadResultView(runId);
          downloadBlob(blob, blob.downloadFilename || '明细总表.xlsx');
        }
        return;
      }
      const latest = checkItems || blueprint ? await refresh() : report;
      if (current.current !== runId || !latest || (latest.status !== 'done' && latest.failure_code !== 'custom_sections_failed')) return;
      if (kind === 'docx' && latest.docx_path) await downloadChatArtifact(runId, latest.docx_path, '汇总报告.docx');
      if (kind === 'xlsx' && latest.xlsx_path) await downloadChatArtifact(runId, latest.xlsx_path, '汇总明细.xlsx');
      if (kind === 'snapshot' && latest.word_truncated && latest.xlsx_path) await downloadChatArtifact(runId, latest.xlsx_path, '汇总明细.xlsx');
    } catch {
      if (current.current === runId) setError('下载失败，请核对源资料查看权限后重试。');
    }
    finally { if (current.current === runId) setBusy(false); }
  }
  if (report?.status === 'not_supported') return onDownloadDetails?<div className="space-y-2"><Button variant="outline" disabled={busy} onClick={()=>void download('xlsx')}>导出全部明细 Excel</Button>{error&&<p role="alert">{error}</p>}</div>:null;
  return <section className="space-y-3 rounded-md border border-faint p-4" aria-label="汇总报告">
    <h3 className="font-semibold">汇总报告</h3>
    {!authorReport && <RuntimeLimitNotice simple value={report?.runtime_limits} />}
    {(report?.report_kind === 'decision' || blueprint) && report.delivery_scope && <dl className="space-y-1 text-xs text-muted-foreground">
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
    {report?.status === 'done' && authorReport ? <>
      <p role="status">{authorReportStatus(report)}</p>
      <AuthorReportDisclosure key={`${report.parent_run_id}:${report.snapshot_hash ?? ''}`} runId={runId} />
    </> : null}
    {report?.status === 'done' && report.report_kind === 'decision' ? <p role="status">已生成{report.row_count != null ? ` · ${report.row_count} 个对象` : ''}。人工修改结果后，请重新生成。</p> : null}
    {firstGeneration ? <p role="status">尚未生成汇总报告</p> : null}
    {report?.status === 'failed' && !firstGeneration ? <p role="alert">{report.failure_code === 'batch_report_children_running'
      ? completionMessage || '生成汇总时还有检查未结束，请刷新结果确认后重新生成汇总报告。'
      : report.reason || '汇总报告生成失败'}</p> : null}
    {error ? <p role="alert">{error}</p> : null}
    <div className="flex flex-wrap gap-2">
      {report?.status === 'done' && report.can_confirm && (authorReport || onConfirmed) && <Button disabled={busy || report.confirmed} onClick={() => void (async () => {
        setBusy(true); setError('');
        try { const next = await confirmBatchReport(runId); if (current.current === runId) { setReport(next); onConfirmed?.(); } }
        catch {
          const reason = '报告或明细已变化，请重新生成后核对。';
          if (current.current !== runId) return;
          if (checkItems) setReport({ ...report, status: 'failed', reason });
          else setError(reason);
        }
        finally { setBusy(false); }
      })()}>{report.confirmed ? '已核对汇总与明细一致' : '我已核对汇总与明细一致'}</Button>}
      {report?.docx_path ? <Button variant="outline" disabled={busy} onClick={() => void download('docx')}>
        {report.failure_code === 'custom_sections_failed' ? '下载标准汇总 Word' : '下载汇总 Word'}
      </Button> : null}
      {report?.xlsx_path || !blueprint && (onDownloadDetails || checkItems)
        ? <Button variant="outline" disabled={busy} onClick={() => void download('xlsx')}>导出全部明细 Excel</Button> : null}
      {report?.can_generate && !(checkItems && (generating || report.status === 'done')) ? <Button variant="outline" disabled={busy || generating}
        onClick={() => void generate()}>{firstGeneration ? '生成汇总报告' : '重新生成汇总报告'}</Button> : null}
    </div>
    {checkItems && report?.status === 'done' && report.word_truncated && report.xlsx_path
      ? <p className="text-sm text-muted-foreground">Word 只列出部分条目。<button type="button" className="ml-1 underline" disabled={busy}
          onClick={() => void download('snapshot')}>下载汇总明细 Excel</button></p> : null}
  </section>;
}

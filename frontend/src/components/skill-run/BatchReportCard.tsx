"use client";
import {RuntimeLimitNotice} from './RuntimeLimitNotice';

import { useCallback, useEffect, useRef, useState } from 'react';
import { Button } from '@/components/ui/button';
import { getBatchReport, regenerateBatchReport, downloadChatArtifact, type BatchReport } from '@/lib/api';

export function BatchReportCard({ runId, runStatus, onDownloadDetails }: {
  runId: string; runStatus?: string; onDownloadDetails?: () => Promise<void>;
}) {
  const [report, setReport] = useState<BatchReport | null>(null);
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  const current = useRef(runId); current.current = runId;
  const refresh = useCallback(async () => {
    try {
      const next = await getBatchReport(runId);
      if (current.current === runId) { setReport(next); setError(''); }
    } catch { if (current.current === runId) setError('读取汇总报告状态失败，请刷新结果重试。'); }
  }, [runId]);
  useEffect(() => { setReport(null); setError(''); setBusy(false); void refresh(); }, [refresh, runStatus]);
  const generating = report?.status === 'pending' || report?.status === 'running';
  useEffect(() => {
    if (!generating && report?.status !== 'waiting') return;
    const timer = window.setInterval(() => void refresh(), 5000);
    return () => window.clearInterval(timer);
  }, [generating, report?.status, refresh]);
  async function generate() {
    if (busy || generating || !report?.can_generate) return;
    setBusy(true); setError('');
    try { const next = await regenerateBatchReport(runId); if (current.current === runId) setReport(next); }
    catch { if (current.current === runId) setError('生成报告没成功，请稍后重试。'); }
    finally { if (current.current === runId) setBusy(false); }
  }
  async function download(kind: 'docx' | 'xlsx') {
    setBusy(true); setError('');
    try {
      const path = kind === 'docx' ? report?.docx_path : report?.xlsx_path;
      if (path) await downloadChatArtifact(runId, path, kind === 'docx' ? '汇总报告.docx' : '明细总表.xlsx');
      else if (kind === 'xlsx') await onDownloadDetails?.();
    } catch { if (current.current === runId) setError('下载失败，请核对源资料查看权限后重试。'); }
    finally { if (current.current === runId) setBusy(false); }
  }
  return <section className="space-y-3 rounded-md border border-faint p-4" aria-label="汇总报告">
    <h3 className="font-semibold">汇总报告</h3>
    <RuntimeLimitNotice value={report?.runtime_limits} />
    {report?.delivery_scope ? <dl className="space-y-1 text-xs text-muted-foreground">
      <div><dt className="inline font-medium">检查完成情况：</dt><dd className="inline">{report.delivery_scope.check}</dd></div>
      <div><dt className="inline font-medium">汇总完整性：</dt><dd className="inline">{report.delivery_scope.summary}</dd></div>
      <div><dt className="inline font-medium">引用核验限制：</dt><dd className="inline">{report.delivery_scope.verification}</dd></div>
    </dl> : null}
    {!report && !error ? <p role="status">正在读取…</p> : null}
    {generating ? <p role="status">生成中，完成后可下载。</p> : null}
    {report?.status === 'waiting' ? <p role="status">批量跑完后自动生成。</p> : null}
    {report?.status === 'done' ? <p role="status">已生成{report.row_count != null ? ` · ${report.row_count} 个对象` : ''}。人工修改结果后，请重新生成。</p> : null}
    {report?.status === 'failed' ? <p role="alert">{report.reason || '汇总报告生成失败'}</p> : null}
    {report?.status === 'not_supported' ? <p>此版本不支持汇总报告</p> : null}
    {error ? <p role="alert">{error}</p> : null}
    <div className="flex flex-wrap gap-2">
      {report?.status === 'done' && report.docx_path ? <Button variant="outline" disabled={busy} onClick={() => void download('docx')}>下载汇总 Word</Button> : null}
      {report?.xlsx_path || onDownloadDetails ? <Button variant="outline" disabled={busy} onClick={() => void download('xlsx')}>导出全部明细 Excel</Button> : null}
      {report?.can_generate ? <Button variant="outline" disabled={busy || generating} onClick={() => void generate()}>重新生成汇总报告</Button> : null}
    </div>
  </section>;
}

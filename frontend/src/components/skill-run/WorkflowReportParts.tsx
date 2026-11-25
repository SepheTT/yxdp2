"use client";
import React, {useEffect, useState} from 'react';
import {getUnifiedSkillRunDetail, getSavedVersionPreview, type SkillRunDetail} from '@/lib/api';
import {readWorkflowV2Trace, type WorkflowV2TraceNode} from '@/components/skill-editor/workflow-mode/v2/workflow-v2-run';
import {checkCompletionRank, checkCompletionLabel, type CheckCompletionValue} from '@/lib/check-result-completion';
import {previewRunResultDetail} from './runResultDetail';
import {CheckCompletion} from './CheckCompletion';
import {PatientRecordReport, type PatientRecordReportValue} from './PatientRecordReport';
import {CheckItemsReport, type CheckItemsReportValue} from './CheckItemsReport';
import {CheckRunnerReport, type CheckRunnerReportValue} from './CheckRunnerReport';
import {EvidenceFloorPanel} from './EvidenceFloorPanel';
import {AuthorResult} from '@/components/result-view/AuthorResult';
import {patientRecordReportText, isPatientRecordReport} from '@/lib/patient-record-report';

export function workflowReportParts(trace: unknown): WorkflowV2TraceNode[] {
  const nodes = readWorkflowV2Trace(trace)?.nodes || [];
  const unique = new Map<string, WorkflowV2TraceNode>();
  for (const node of nodes) if (node.type === 'skill' && node.status !== 'skipped')
    unique.set(`${node.node_id}:${node.iteration_index ?? ''}`, node);
  return [...unique.values()];
}

/** A trial parent can own production children. Choose by the CHILD's saved purpose. */
export async function readWorkflowChild(entry: WorkflowV2TraceNode): Promise<SkillRunDetail> {
  const id = entry.child_run_id!;
  const detail = entry.child_run_purpose === 'studio_eval'
    ? previewRunResultDetail(await getSavedVersionPreview(id)) : await getUnifiedSkillRunDetail(id);
  if (detail.run_id !== id) throw new Error('child_identity_mismatch');
  return detail;
}

function Part({entry}: {entry: WorkflowV2TraceNode}) {
  const [saved, setSaved] = useState<{id: string; detail?: SkillRunDetail; error?: boolean} | null>(null);
  const id = entry.child_run_id;
  useEffect(() => {
    let current = true;
    if (id) void readWorkflowChild(entry).then(detail => {if (current) setSaved({id, detail});})
      .catch(() => {if (current) setSaved({id, error:true});});
    return () => {current = false;};
  }, [id, entry.child_run_purpose]);
  const detail = saved && saved.id === id ? saved.detail : undefined;
  const completion = detail?.result_completion || entry.result_completion as CheckCompletionValue | undefined;
  const analysis = detail?.analysis_result || {};
  const report = (analysis.patient_record_report_view || analysis.output_object) as Record<string, unknown> | undefined;
  const itemReport = report?.schema_version === 'check_items/v1';
  const structured = itemReport || report?.schema_version === 'check_runner/v1'
    || isPatientRecordReport(report);
  return <section className="space-y-4 rounded-md border p-4" aria-label={entry.label || '检查部分'}>
    <h2 className="font-semibold">{entry.label || '检查部分'} · {entry.status === 'success' ? checkCompletionLabel(completion) : entry.status === 'failed' ? '失败' : '未执行完成'}</h2>
    {!itemReport && <p className="text-sm">应查 {completion?.expected ?? '范围待核对'}{completion?.expected != null ? ' 项' : ''}、完成 {completion?.checked ?? 0} 项
      {completion ? `；有问题 ${completion.issue_count} 项、需人工 ${completion.manual_count} 项` : ''}</p>}
    {!itemReport && completion?.state === 'complete' && completion.coverage_known && completion.expected === 0 && <p>范围内未找到符合条件的记录</p>}
    {(!structured || !detail) && <CheckCompletion value={completion} />}
    {!id ? <p>这部分尚未产生可读取的结果。</p> : saved && saved.id === id && saved.error ? <p role="alert">无法读取这部分结果，或你没有访问权限。请打开完整结果核对。</p>
      : !detail ? <p role="status">正在读取这部分结果…</p>
      : report?.schema_version === 'check_items/v1' ? <CheckItemsReport report={{...report, result_completion:completion} as CheckItemsReportValue} readOnly technicalAccess={detail.technical_access} />
      : report?.schema_version === 'check_runner/v1' ? <CheckRunnerReport report={{...report, result_completion:completion} as CheckRunnerReportValue} />
      : structured ? <PatientRecordReport report={{...report, result_completion:completion} as PatientRecordReportValue} />
      : detail.result_view ? <AuthorResult runId={id} view={detail.result_view} />
      : <>{typeof analysis.output === 'string' && !/^[\s]*[\[{]/.test(analysis.output) && <p className="whitespace-pre-wrap">{patientRecordReportText(analysis.output)}</p>}
        <EvidenceFloorPanel value={analysis.evidence_floor || report?.evidence_floor} /></>}
    {id && <a className="text-primary underline" href={`/skill-runs/${encodeURIComponent(id)}`}>打开该部分完整结果</a>}
  </section>;
}

export function WorkflowReportParts({trace, completion}: {trace: unknown; completion?: CheckCompletionValue}) {
  const parts = workflowReportParts(trace);
  // Unfinished parts precede clear ones; execution order stays stable within a group.
  const rank = (p: WorkflowV2TraceNode) => checkCompletionRank(p.result_completion as CheckCompletionValue);
  return <section className="space-y-5" aria-label="各部分检查结果">
    <CheckCompletion value={completion} summaryOnly />
    {[...parts].sort((a,b) => rank(a)-rank(b)).map(p => <Part key={`${p.node_id}:${p.iteration_index ?? ''}:${p.child_run_id || ''}`} entry={p} />)}
  </section>;
}

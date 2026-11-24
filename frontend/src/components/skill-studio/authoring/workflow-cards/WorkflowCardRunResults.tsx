"use client";
import { useState } from 'react';
import { getSavedVersionPreview, getUnifiedSkillRunDetail, type SkillRunDetail } from '@/lib/api';
import {checkCompletionLabel, type CheckCompletionValue} from '@/lib/check-result-completion';
import { Button } from '@/components/ui/button';
import { Dialog, DialogContent, DialogHeader, DialogTitle, DialogDescription } from '@/components/ui/dialog';
import { previewRunResultDetail } from "@/components/skill-run/runResultDetail";
import { RunResultRenderer } from '@/components/skill-run/RunResultRenderer';
import { stepGrounding, stepInputFields, stepOutputEntries, readWorkflowV2Trace, type WorkflowV2TraceNode } from '@/components/skill-editor/workflow-mode/v2/workflow-v2-run';
import { workflowV2ReasonMessage } from '@/components/skill-editor/workflow-mode/v2/workflow-v2-copy';
import { AnswerSourcesWithPreview } from '@/components/knowledge-sources/AnswerSourcesWithPreview';
import type { KnowledgeSourceOwner } from '@/lib/knowledge-source-preview';
import { generalRunKnowledgeSourceOwner } from '@/lib/knowledge-source-preview';
import { cardRunStatusLabel, projectCardRunResults } from './workflow-card-run-projection';

function entriesCompletionLabel(entries: WorkflowV2TraceNode[]) {
  const children = entries.filter(e => e.child_run_id || e.type === 'skill');
  const labels = children.map(e => checkCompletionLabel(e.result_completion as CheckCompletionValue));
  return ['没查完', '覆盖范围待核对', '运行中', '需人工', '有问题'].find(l => labels.includes(l))
    || (labels.length && labels.every(l => l === '没有符合的对象') ? '没有符合的对象'
      : labels.length ? '完整无问题' : '覆盖范围待核对');
}

function NodeResult({ entry, purpose, grounding, sourceOwner, summariesHidden }: {
  entry: WorkflowV2TraceNode; purpose?: string; grounding?: unknown; sourceOwner?: KnowledgeSourceOwner | null;
  summariesHidden?: boolean;
}) {
  const inputs = stepInputFields(entry);
  // table_prepare consumes this start field as configuration, never a result.
  // Historical flows without a card snapshot also render their start step here.
  const summaries = entry.outputs_summary as Record<string, unknown> | undefined;
  const candidate = entry.type === 'start_input' ? summaries?.mapping as {preview?: string} | undefined : undefined;
  // Trace previews may be truncated JSON. Recognize its explicit column map
  // without treating an ordinary author's same-named text input as settings.
  const mapping = typeof candidate?.preview === 'string' && candidate.preview.trimStart().startsWith('{')
    && /"column_mapping"\s*:\s*\{/.test(candidate.preview) ? candidate : undefined;
  const outputEntry = mapping ? {...entry, outputs_summary: Object.fromEntries(Object.entries(summaries || {}).filter(([key]) => key !== 'mapping'))} : entry;
  const outputs = stepOutputEntries(outputEntry, key => ({ text: '文字结果', object: '数据结果', items: '逐项结果', item_statuses: '逐项状态', values: '整合结果' }[key] || '结果'))
    .filter(o => !((o.count === 0 || o.count === null) && ['', '[]', '{}'].includes(o.preview.trim())));
  const ownGrounding = stepGrounding(entry, grounding);
  const child = typeof entry.child_run_id === 'string' ? entry.child_run_id : null;
  const [detail, setDetail] = useState<SkillRunDetail | null>(null);
  const [open, setOpen] = useState(false);
  const [error, setError] = useState('');
  const readerReason = typeof entry.error_message === 'string' ? entry.error_message.trim() : '';
  const failureReason = entry.error_code
    ? workflowV2ReasonMessage(entry.error_code, '这一步未能完成，请核对输入及该次运行。')
    : /[\u3400-\u9fff]/.test(readerReason) ? readerReason : null;
  async function openChild() {
    if (!child) return;
    setOpen(true); setDetail(null); setError('');
    try {
      const result = entry.child_run_purpose === 'studio_eval'
        ? previewRunResultDetail(await getSavedVersionPreview(child)) : await getUnifiedSkillRunDetail(child);
      if (result.run_id !== child) throw new Error('mismatch');
      setDetail(result);
    } catch { setError('无法读取这个子运行，或你没有访问权限。'); }
  }
  return <div className="space-y-2 rounded-md border p-3 text-sm">
    <p>{entry.label || '处理步骤'} · {entry.status === 'success' ? child || entry.type === 'skill' ? checkCompletionLabel(entry.result_completion as CheckCompletionValue) : '已处理' : entry.status === 'failed' ? '失败' : '未完成'}</p>
    {failureReason && <p role="alert">{failureReason}</p>}
    <p className="text-xs text-muted-foreground">{inputs.length ? '这里只显示本次输入和结果的部分摘要' : '这里只显示部分结果摘要，本步没有保存输入摘要'}；完整结果请打开对应运行。</p>
    {!summariesHidden && inputs.map(i => <p key={i.label}>{i.label}：{i.value}</p>)}
    {!summariesHidden && mapping?.preview && <details className="text-xs text-muted-foreground"><summary className="cursor-pointer">查看本次表格的列设置</summary><pre className="mt-2 whitespace-pre-wrap break-words">{mapping.preview}</pre></details>}
    {!summariesHidden && outputs.filter(o => !o.preview.includes('"child_run_id"')).map((o, i) => <p className="whitespace-pre-wrap" key={i}>{o.label}{o.count !== null ? ` · ${o.count} 条` : ''}：{o.preview || '仅数量摘要'}</p>)}
    {!summariesHidden && !outputs.length && <p className="text-muted-foreground">无可展示的结果摘要。</p>}
    {child && (purpose === 'studio_eval' ? <Button size="sm" variant="outline" onClick={() => void openChild()}>打开子运行完整结果</Button>
      : <a className="text-primary underline" href={`/skill-runs/${encodeURIComponent(child)}`}>打开子运行完整结果</a>)}
    {ownGrounding && <AnswerSourcesWithPreview grounding={ownGrounding} owner={sourceOwner || null} />}
    <Dialog open={open} onOpenChange={setOpen}><DialogContent className="max-w-3xl max-h-[85vh] overflow-y-auto"><DialogHeader><DialogTitle>子运行完整结果</DialogTitle><DialogDescription>按该次运行保存的精确版本读取，访问权限由原结果接口检查。</DialogDescription></DialogHeader>
      {error ? <p role="alert">{error}</p> : detail ? <><p className="text-sm">运行版本：{detail.skill_version_snapshot?.version_label || '名称未记录'} · {detail.skill_version_id}</p>
        <RunResultRenderer detail={detail} sourceOwner={generalRunKnowledgeSourceOwner(detail.run_id)} /></> : <p role="status">正在读取子运行…</p>}
    </DialogContent></Dialog>
  </div>;
}

export function WorkflowCardRunResults({ snapshot, trace, status, purpose, grounding, runId, summariesHidden }: {
  snapshot?: unknown; trace?: unknown; status: string; purpose?: string; grounding?: unknown; runId: string;
  summariesHidden?: boolean;
}) {
  const results = projectCardRunResults(snapshot, trace, status);
  const historical = readWorkflowV2Trace(trace);
  const owner = generalRunKnowledgeSourceOwner(runId);
  if (!results && !historical) return null;
  return <section aria-label="流程分步结果" className="space-y-3">
    <h3 className="font-semibold">流程分步结果</h3>
    {results ? <ol className="space-y-3">{results.map((result, index) => <li key={result.step.step_id}>
      <details className="rounded-md border p-3" data-card-result={result.step.step_id}>
        <summary className="cursor-pointer text-sm">{index + 1}. {result.step.label} · {result.status === 'success' ? entriesCompletionLabel(result.entries) : cardRunStatusLabel[result.status]}</summary>
        <div className="mt-3 space-y-3"><p className="text-sm">{result.step.skill_name} · 固定版本 {result.step.version_label || '名称未记录'} · {result.step.skill_version_id}</p>
          {result.status === 'partial' && <p role="alert" className="text-sm">部分对象未完成。下游可能继续执行，请同时核对逐项状态和最终输出。</p>}
          {result.incompleteRange && <p role="status" className="text-sm">逐项记录不完整，无法证明全部对象完成。</p>}
          {result.entries.filter(e => e.iteration_index == null).map(e => <NodeResult key={e.node_id} entry={e} purpose={purpose} grounding={grounding} sourceOwner={owner} summariesHidden={summariesHidden} />)}
          {result.items.map(item => <details key={item.index} className="rounded-md border p-3"><summary className="cursor-pointer text-sm">对象 {item.index + 1} · {item.status === 'success' ? entriesCompletionLabel(item.entries) : cardRunStatusLabel[item.status]}</summary>
            <div className="mt-2 space-y-2">{item.entries.map(e => <NodeResult key={e.node_id} entry={e} purpose={purpose} grounding={grounding} sourceOwner={owner} summariesHidden={summariesHidden} />)}{!item.entries.length && <p className="text-sm">没有可查看的处理记录。</p>}</div></details>)}
          {!result.entries.length && <p className="text-sm">这一步没有执行记录。</p>}
        </div>
      </details>
    </li>)}</ol> : <>
      <p className="text-sm text-muted-foreground">此历史运行没有卡片映射，按当次保存的节点结构展示。</p>
      {historical?.nodes.map((entry, i) => <NodeResult key={`${entry.node_id}:${entry.iteration_index}:${i}`} entry={entry} purpose={purpose} grounding={grounding} sourceOwner={owner} summariesHidden={summariesHidden} />)}
    </>}
  </section>;
}

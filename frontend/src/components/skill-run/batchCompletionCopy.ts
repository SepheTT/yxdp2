import type { CheckCompletionCounts, CheckCompletionValue } from '@/lib/check-result-completion';
import { getSkillRunStatusMeta, isTerminalSkillRunStatus } from './skillRunStatus';

export type BatchWritingCounts = { completed: number; running: number; unfinished: number };

// Both existing batch summaries expose these persisted completion/execution facts.
export type BatchCompletionSummary = {
  status?: string;
  execution_status?: string;
  safe_reason?: string;
  completion_counts?: CheckCompletionCounts;
  counts?: { total?: number };
  writing_counts?: BatchWritingCounts;
  items?: { status?: string; execution_status?: string; started_at?: string | null; stop_requested?: boolean; result_completion?: CheckCompletionValue }[];
};

function completionFacts(summary?: BatchCompletionSummary | null) {
  const items = summary?.items || [];
  const counts = summary?.completion_counts;
  const executions = items.map(item => item.execution_status || item.status);
  const cancelled = executions.filter(status => status === 'cancelled').length;
  const failed = executions.filter(status => status === 'failed').length;
  const stoppedBeforeStart = (item: (typeof items)[number]) => isTerminalSkillRunStatus(summary?.status)
    && item.execution_status === 'queued' && !item.started_at && item.stop_requested === true;
  // A cancelled parent can retain never-started ledger items as pending. Those
  // are unfinished, whereas queued/running child executions still need to stop.
  const running = executions.length
    ? items.filter(item => !stoppedBeforeStart(item)
      && ['enqueueing', 'queued', 'running', 'cancel_requested'].includes(item.execution_status || item.status || '')).length
    : counts?.processing || 0;
  const unstarted = isTerminalSkillRunStatus(summary?.status)
    ? items.filter(item => (['pending', 'not_run'].includes(item.execution_status || item.status || '') || stoppedBeforeStart(item))
      && item.result_completion?.state !== 'incomplete').length : 0;
  const incomplete = Math.max(counts?.incomplete || 0, cancelled + failed,
    items.filter(item => item.result_completion?.state === 'incomplete').length) + unstarted;
  return { counts, running, incomplete, cancelled, failed };
}

export type BatchProcessProgress = { completion: string; reason?: string };

export function batchProcessProgress(runStatus: string, summary?: BatchCompletionSummary | null): BatchProcessProgress {
  if (!summary) return { completion: "尚未读取完成份数", reason: "可在结果页刷新后查看。" };
  if (summary.execution_status === "not_run") {
    return { completion: "这批尚未开始检查", reason: summary.safe_reason };
  }

  const { counts, running, incomplete, cancelled, failed } = completionFacts({
    ...summary, status: summary.status || runStatus,
  });
  const writing = summary.writing_counts;
  // The table summary returns per-group completion receipts rather than aggregate completion counts.
  const items = summary.items ?? [];
  const tableItems = !counts && !writing && summary.counts?.total === items.length
    && items.every(item => item.result_completion) ? items : null;
  const completed = writing?.completed ?? counts?.completed
    ?? tableItems?.filter(item => item.result_completion?.state === "complete").length;
  const active = writing?.running ?? (tableItems?.filter(item => item.result_completion?.state === "processing").length ?? running);
  const unfinished = writing?.unfinished ?? (tableItems?.filter(item => item.result_completion?.state === "incomplete").length ?? incomplete);
  const unknown = writing ? 0 : counts?.coverage_unknown
    ?? tableItems?.filter(item => item.result_completion?.state === "coverage_unknown").length ?? 0;
  const manual = writing ? 0 : counts?.manual
    ?? tableItems?.filter(item => item.result_completion?.state === "complete" && item.result_completion.manual_count > 0).length ?? 0;
  const total = writing ? writing.completed + writing.running + writing.unfinished : counts?.total ?? tableItems?.length;
  const valid = (value: unknown): value is number => typeof value === "number" && Number.isSafeInteger(value) && value >= 0;
  const hasCounts = valid(total) && valid(completed) && [active, unfinished, unknown].every(valid)
    && valid(manual) && manual <= completed && completed + active + unfinished + unknown === total;

  if (!hasCounts || !total) {
    return { completion: isTerminalSkillRunStatus(summary.status || runStatus) ? "这次没有记录完成份数" : "正在逐份处理材料" };
  }
  if (completed === total) {
    return {
      completion: `${total} 份全部完成`,
      reason: manual ? `其中 ${manual} 份仍需人工核对，可查看逐份结果。` : undefined,
    };
  }

  const parts = [`${completed} 份完成`];
  if (active) parts.push(`${active} 份进行中`);
  if (unfinished) parts.push(`${unfinished} 份没跑完`);
  if (unknown) parts.push(`${unknown} 份需核对检查范围`);
  const reasons = [
    cancelled ? `${cancelled} 份已取消` : "",
    failed ? `${failed} 份运行失败` : "",
    manual ? `${manual} 份仍需人工核对` : "",
  ].filter(Boolean);
  return {
    completion: parts.join("，"),
    reason: reasons.length ? `${reasons.join("，")}，可查看逐份结果。`
      : unfinished || unknown ? "可在逐份结果里查看原因。" : undefined,
  };
}

export function batchCompletionStatus(runStatus: string, summary?: BatchCompletionSummary | null) {
  const status = getSkillRunStatusMeta(summary?.status || runStatus);
  if (summary?.writing_counts) {
    const {completed, running, unfinished} = summary.writing_counts;
    if (running || !isTerminalSkillRunStatus(summary.status || runStatus))
      return { ...status, badge: 'info' as const, label: '进行中' };
    if (unfinished) return { ...status, badge: 'warning' as const,
      label: `${completed ? '部分完成' : '未完成'} · ${unfinished} 份未完成` };
    if (completed) return { ...status, badge: 'success' as const, label: '已完成' };
    return { ...status, badge: 'warning' as const, label: '未完成' };
  }
  if (!isTerminalSkillRunStatus(summary?.status || runStatus)) return status;
  if (summary?.execution_status === 'not_run')
    return { ...status, badge: 'warning' as const, label: '未开始检查' };
  const { counts, running, incomplete } = completionFacts(summary);
  if (running) return { ...status, badge: 'info' as const, label: `仍有 ${running} 份检查在运行` };
  if (incomplete) return { ...status, badge: 'warning' as const,
    label: `${counts?.completed ? '部分完成' : '未完成'} · ${incomplete} 份未完成` };
  // A successful wrapper alone cannot prove that every object was checked.
  if (counts && counts.total > 0 && counts.completed === counts.total && !counts.coverage_unknown)
    return { ...status, badge: 'success' as const, label: '已完成' };
  if (!counts && (summary?.status || runStatus) !== 'success') return status;
  return { ...status, badge: 'warning' as const, label: '检查范围待核对' };
}

export function batchReportCompletionMessage(summary: BatchCompletionSummary, canContinue?: boolean) {
  if (summary.writing_counts) {
    const {running, unfinished} = summary.writing_counts;
    if (running || summary.status && !isTerminalSkillRunStatus(summary.status))
      return '正在逐份整理，结束后可生成汇总报告。';
    if (unfinished) return `有 ${unfinished} 份未完成。` + (canContinue
      ? '可点击“补跑未完成的”，完成后重新生成汇总报告。'
      : '请查看逐份结果中的未完成原因。');
    return '整理已结束，可重新生成汇总报告。';
  }
  if (summary.execution_status === 'not_run') return summary.safe_reason || '本批病历均未开始检查，请查看逐份原因后重新提交。';
  const { counts, running, incomplete, cancelled, failed } = completionFacts(summary);
  if (running) return `仍有 ${running} 份检查在运行，结束后可重新生成汇总报告。`;
  if (summary.status && !isTerminalSkillRunStatus(summary.status))
    return '逐项检查进行中，结束后可重新生成汇总报告。';
  if (incomplete) {
    const reasons = [cancelled ? `已取消 ${cancelled} 份` : '', failed ? `失败 ${failed} 份` : ''].filter(Boolean);
    return `有 ${incomplete} 份未完成${reasons.length ? `（按执行状态：${reasons.join('、')}）` : ''}。` + (canContinue
      ? '可点击“补跑未完成的”，完成后重新生成汇总报告。'
      : '请查看每份结果中的未完成原因，补齐检查后重新生成汇总报告。');
  }
  if (counts?.coverage_unknown) return '已有结果，检查范围待核对。';
  return '检查已结束，可重新生成汇总报告。';
}

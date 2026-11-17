import type { CheckCompletionCounts, CheckCompletionValue } from '@/lib/check-result-completion';
import { getSkillRunStatusMeta, isTerminalSkillRunStatus } from './skillRunStatus';

// Both existing batch summaries expose these persisted completion/execution facts.
export type BatchCompletionSummary = {
  status?: string;
  execution_status?: string;
  safe_reason?: string;
  completion_counts?: CheckCompletionCounts;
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

export function batchCompletionStatus(runStatus: string, summary?: BatchCompletionSummary | null) {
  const status = getSkillRunStatusMeta(summary?.status || runStatus);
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
  return { ...status, badge: 'warning' as const, label: '完成情况待核对' };
}

export function batchReportCompletionMessage(summary: BatchCompletionSummary, canContinue?: boolean) {
  if (summary.execution_status === 'not_run') return summary.safe_reason || '本批病历均未开始检查，请查看逐份原因后重新提交。';
  const { running, incomplete, cancelled, failed } = completionFacts(summary);
  if (running) return `仍有 ${running} 份检查在运行，结束后可重新生成汇总报告。`;
  if (summary.status && !isTerminalSkillRunStatus(summary.status))
    return '逐项检查进行中，结束后可重新生成汇总报告。';
  if (incomplete) {
    const reasons = [cancelled ? `已取消 ${cancelled} 份` : '', failed ? `失败 ${failed} 份` : ''].filter(Boolean);
    return `有 ${incomplete} 份未完成${reasons.length ? `（${reasons.join('、')}）` : ''}。` + (canContinue
      ? '可点击“补跑未完成的”，完成后重新生成汇总报告。'
      : '请查看每份结果中的未完成原因，补齐检查后重新生成汇总报告。');
  }
  return '检查已结束，可重新生成汇总报告。';
}

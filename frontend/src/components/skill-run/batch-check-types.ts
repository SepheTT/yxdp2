import type { OriginalSource } from "./ReportSources";

export type BatchResource = { encounter_id: string; version_id: string };
export type BatchIssue = {
  issue_id: string; problem: string; trigger: string; reasoning: string; recommendation: string;
  evidence_floor_verdict?: string; evidence_floor_reasons?: string[];
  original_sources?: OriginalSource[];
  record_evidence_status: string; basis_status: string; clinical_review_status: string;
};
export type BatchItem = BatchResource & {
  reused?: boolean;
  retry_available?: boolean; retry_block_reason?: string | null; started_at?: string | null; ended_at?: string | null; duration_ms?: number | null;
  stop_requested?: boolean;
  result_completion?: import("@/lib/check-result-completion").CheckCompletionValue;
  item_index: number; child_run_id: string | null; record_label: string | null;
  execution_status: string; status: 'success' | 'not_applicable' | 'partial' | 'not_completed' | 'failed' | 'not_run';
  report_url: string | null; issue_count: number | null; blocked_issue_count: number | null;
  not_checked_count: number | null; analysis_completion: string | null; ledger_status: string | null;
  class_confirmation_count?: number | null;
  checked_object_count?: number;
  scope_unconfirmed_count?: number;
  expected_complete: boolean | null; record_evidence_status: string | null; basis_status: string | null;
  clinical_review_status: string | null; safe_reason: string | null; issues: BatchIssue[];
  summary_notes?: string[];
  partial_findings?: { fact_id: string; sources: OriginalSource[] }[];
  check_items?: import('./CheckItemsReport').CheckItem[];
  completion?: import('./CheckItemsReport').CheckItemsReportValue['completion'];
  manual_required_pairs?: number; out_of_scope_pairs?: number;
};
export type BatchSummary = {
  decision_projection?: import('@/components/decision-rules/types').DecisionProjection;
  owner_user_id?: string;
  kind: 'encounter_batch_summary_v1'; run_id: string; status: string; unfinished: boolean;
  execution_status?: string; safe_reason?: string;
  can_continue?: boolean;
  preparation_status?: 'pending' | 'ready' | 'source_updated';
  completion_counts?: import("@/lib/check-result-completion").CheckCompletionCounts;
  wrapper_version_id: string; counts: Record<string, number>; items: BatchItem[];
};
export const batchStatusLabel = { success: '成功', not_applicable: '无相关用药/不适用（检查已完成）', partial: '部分完成', not_completed: '未完成检查', failed: '失败', not_run: '未运行' };
export const verificationLabel = (value: string | null) => ({ verified: '已核实', partial: '部分核实', blocked: '已阻断',
  source_verified: '来源已核实', not_found: '未找到', unverified: '未核实', pending_pharmacist_review: '待药师审核',
  complete: '完整', not_applicable: '不适用' }[value || ''] || value || '未知');

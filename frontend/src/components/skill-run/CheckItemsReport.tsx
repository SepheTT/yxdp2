"use client";
import type {CheckCompletionValue} from "@/lib/check-result-completion";
import type {ResultDisplay} from "@/lib/result-visibility";
import type {RecordCitationLocation} from "@/lib/patient-record-location";
import type {OriginalSource} from "./ReportSources";
import {PacketCheckItemsReport} from "./PacketCheckItemsReport";
import type {PacketResultSummary} from "./packet-result-model";

export type TableSourceOwner = {runId: string; itemIndex: number | 'current'};
export type CalculationValue = {
  dates?: string[] | null;
  occurrences_by_date?: Record<string, number>;
  daily_member_counts?: Record<string, number>;
  daily_member_indices?: Record<string, number[]>;
  items?: Record<string, {value?: string; unit?: string; by_day?: Record<string, string>}>;
  comparisons?: Record<string, {difference?: string; relation?: string}>;
};
export type CalculationWitness = Omit<OriginalSource, 'excerpt'> & {quote: string; wire_ref?: string};
export type CalculationObject = {object_id:string; name:string; member_count:number;
  member_urls?: string[];
  outputs:{step_id:string; value:CalculationValue; gaps:string[]}[]};
export type CalculationEmptyScope = {
  counts: {include:number; exclude:number; pending:number};
  examples: {name:string; route?:string | null; decision:"exclude" | "pending"; matched:number[]}[];
  quotes: string[];
  rules: {number:number; decision:"include" | "exclude";
    conditions:{field:string; op:"eq" | "contains" | "in"; value:string | string[]}[]}[];
  unmatched:"exclude" | "pending";
};
export type CalculationProjection = {objects:CalculationObject[]; empty_scope?:CalculationEmptyScope | null};

/** Where a per-object standard came from: the declared package's own title, section and match level. */
type ReferenceReviewEntry = {label: string; href: string};
export type ReferenceLookupMeta = {id?: string; adapter: string; section: string; title: string; level_text?: string; provider?: string;
  review_entry?: ReferenceReviewEntry};
export type ReferenceLookupCoverage = {id: string; adapter: string; check_ids?: string[]; sections: string[];
  identities: {object_ids: string[]; state: 'found' | 'unavailable'; sections_missing: string[]; notice: string; review_entry?: ReferenceReviewEntry | null}[]};
export type CheckItem = {
  object_id: string; check_id: string; object_name: string; object_source_role?: string; check_label: string;
  conclusion_code: 'issue' | 'no_concern' | 'manual_required' | 'not_checked' | 'not_applicable' | 'out_of_scope';
  origin?: 'model' | 'host_missing' | 'host_scope' | 'host_reference';
  completion_state?: 'done' | 'manual_required' | 'not_checked';
  conclusion: string; proposed_conclusion?: string; proposed_conclusion_code?: string; reason: string; recommendation: string;
  basis: (OriginalSource & { quote: string; wire_ref?: string; role: 'object_original' | 'reference_original' | 'local_rule_original' | 'background' | 'calculation'; source_role?: string; rule_id?: string; rule_origin?: string; skill_version_id?: string; general_run_id?: string; channel?: string; row?: number;
    version_id?: string; parse_run_id?: string; table_ref?: Record<string, unknown>; column_name?: string; fields?: Record<string, unknown>; cell_ref?: import('@/lib/api').ResultSource['cell_ref'];
    calculation_result?: CalculationValue; calculation_witnesses?: CalculationWitness[]; reference_lookup?: ReferenceLookupMeta })[];
  basis_status: { object_original: string; reference_original: string; local_rule_original?: string }; evidence_floor_verdict: string;
  execution_errors?: string[]; hard_failures?: string[]; format_errors?: string[];
  gap_reasons: string[]; review_reasons?: string[]; rejected_citations?: { code: string }[]; clinical_review_status: string;
  raw_answer?: {label?: string; reason?: unknown; recommendation?: string} | null;
  normalized_label?: string | null; adoption_status?: 'adopted' | 'rejected' | 'not_adopted';
  execution_status?: 'completed' | 'uncompleted' | 'host_completed';
  policy_applied?: boolean; policy_notice?: string; general_policy_topic_refs?: string[]; basis_mode?: string | null;
  evidence_warnings?: {code: string; ref?: string; mentions?: unknown}[];
  preparation_warnings?: {code: string; notice?: string; discarded_count?: number; discarded?: {segment_id: string; proposal_index: number; code?: string; relation_gap?: unknown}[]}[];
};
export type PacketPresentation = {
  labels: Record<import('@/lib/report-blueprint').ReportStatus, string>;
  object_names: Record<string, string>;
  recommendations: string[];
};

export type CheckItemsReportValue = {
  result_completion?: CheckCompletionValue;
  display?: ResultDisplay;
  schema_version: 'check_items/v1'; record_reading_contract?: 'bound_document_items_v1';
  table_review_contract?: 'frozen_table_items_v1'; table_ref?: {file_id: string; sheet: string; row_indices: number[]; source_type: string}; overall_verdict?: string;
  evidence_policy?: string;
  calculation_segments?: CalculationProjection;
  coverage_snapshot?: {local_rule_snapshot?: {skill_rule_basis?: string}; object_ids?: string[]; check_ids?: string[];
    checks?: {check_id: string; label: string}[];
    objects?: {object_id: string; name?: string; raw_fields?: Record<string, unknown>;
      sources?: RecordCitationLocation[];
      members?: {row_id?: string; data_type?: string; raw_fields?: Record<string, unknown>; sources?: RecordCitationLocation[]}[]}[];
    packet_v2?: {answer_contract?: {label_aliases: Record<string, string>}; [key: string]: unknown}};
  preparation_coverage?: {reference_lookups?: ReferenceLookupCoverage[]; target_selection?: {schema_version?: string; decisions?: {object_id: string; state: string; reason?: string}[]; counts?: {candidate:number;included:number;excluded:number;unknown:number}}; narrative?: {counts?: {rejected?: number}; segments?: {status: string}[]};
    background_delivery?: {referenced_count:number;not_used_count:number;unread_count:number;all_retained_fallback:boolean;
      candidates:{row_id:string;name:string|null;source:string;time:(string|null)[];reason:string;referenced:boolean;unread:boolean}[]}};
  encounter_ref?: { encounter_id: string; version_id: string }; items: CheckItem[];
  object_scope?: {mode: 'scope_first/v1'; excluded_objects: number; call_usage?: {http_attempts: number; logical_calls: number; prompt_tokens: number | null; unknown_usage_attempts: number}; decisions: {object_id: string; decision: string; scope_quote?: string; reason?: string; check_ids?: string[]; items?: CheckItem[]}[]};
  record_identity?: { label: string };
  completion: { status: string; expected_pairs: number; addressed_pairs: number; resolved_pairs: number;
    model_pairs?: number; host_pairs?: number; uncompleted_pairs?: number; clinical_manual_pairs?: number;
    scope_excluded_objects?: number; uncertain_objects?: number; host_scope_pairs?: number; scope_checked_pairs?: number; assessed_pairs?: number;
    model_submitted_pairs: number; host_missing_pairs: number; stop_reason: string | null; counts: Record<string, number> };
  clinical_review_status: string;
};

export type PacketReaderReport = CheckItemsReportValue & {packet_presentation?: PacketPresentation};

export function CheckItemsReport({report, inProgress = false, readOnly = false, tableSource, packetSummary, authorReferenceId, headerStatus, referenceReasonInAuthor, capacityReasonInAuthor, technicalAccess}: {
  report: PacketReaderReport; inProgress?: boolean; readOnly?: boolean; tableSource?: TableSourceOwner;
  packetSummary?: PacketResultSummary; authorReferenceId?: string; headerStatus?: string; referenceReasonInAuthor?: boolean;
  capacityReasonInAuthor?: boolean;
  technicalAccess?: boolean;
}) {
  if (!report.completion || !Array.isArray(report.items)) throw new Error('Invalid saved check report');
  return <PacketCheckItemsReport report={report} inProgress={inProgress} readOnly={readOnly}
    tableSource={tableSource} packetSummary={packetSummary} authorReferenceId={authorReferenceId} headerStatus={headerStatus}
    referenceReasonInAuthor={referenceReasonInAuthor} capacityReasonInAuthor={capacityReasonInAuthor}
    technicalAccess={technicalAccess} />;
}

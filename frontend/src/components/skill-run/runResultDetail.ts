import type { SavedVersionPreviewDetail, SkillRunDetail } from '@/lib/api';

/** Carry the saved projection through every trial entry, including failed organization. */
export function previewRunResultDetail(detail: SavedVersionPreviewDetail<unknown>): SkillRunDetail {
  const report = detail.output_object as {encounter_ref?: unknown; facts?: unknown; issues?: unknown} | null;
  return {
    ...detail, runner_scope: 'general', events: [], error: detail.error_text,
    result_view: detail.result_view, result_view_source: detail.result_view_source,
    analysis_result: { output: detail.output, output_object: detail.output_object, artifacts: detail.artifacts,
      ...(report?.encounter_ref && Array.isArray(report.facts) && Array.isArray(report.issues) ? {patient_record_report: {}} : {}) },
  };
}

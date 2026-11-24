import type { SavedVersionPreviewDetail, SkillRunDetail } from '@/lib/api';

/** Carry the saved projection through every trial entry, including failed organization. */
export function previewRunResultDetail(detail: SavedVersionPreviewDetail<unknown>): SkillRunDetail {
  const { output, ...preview } = detail;
  return {
    ...preview, runner_scope: 'general', events: [], error: detail.error_text,
    result_view: detail.result_view, result_view_source: detail.result_view_source,
    analysis_result: { output, output_object: detail.output_object, artifacts: detail.artifacts,
      patient_record_report_view: detail.patient_record_report_view },
  };
}

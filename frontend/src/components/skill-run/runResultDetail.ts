import type { SavedVersionPreviewDetail, SkillRunDetail } from '@/lib/api';
import {isPatientRecordReport} from '@/lib/patient-record-report';

/** Carry the saved projection through every trial entry, including failed organization. */
export function previewRunResultDetail(detail: SavedVersionPreviewDetail<unknown>): SkillRunDetail {
  return {
    ...detail, runner_scope: 'general', events: [], error: detail.error_text,
    result_view: detail.result_view, result_view_source: detail.result_view_source,
    analysis_result: { output: detail.output, output_object: detail.output_object, artifacts: detail.artifacts,
      ...(isPatientRecordReport(detail.output_object) ? {patient_record_report: {}} : {}) },
  };
}

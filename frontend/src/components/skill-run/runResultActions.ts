import type { SkillRunDetail } from '@/lib/api';
import { downloadResultView, downloadBatchCheck, downloadTableReview } from '@/lib/api';
import { downloadBlob } from '@/lib/artifact-export';

export function batchResultKind(detail: SkillRunDetail): 'record' | 'table' | null {
  if ((detail.analysis_result?.batch_check_summary as {kind?: string})?.kind === 'encounter_batch_summary_v1') return 'record';
  if ((detail.analysis_result?.table_review_summary as {kind?: string})?.kind === 'user_table_review/v1') return 'table';
  return null;
}
export function runAgainHref(detail: SkillRunDetail): string | null {
  const skill = detail.capability_skill_id || detail.primary_skill_id || detail.skill_id;
  if (!skill) return null;
  const query = new URLSearchParams();
  if (detail.capability_version_id) query.set('skill_version_id', detail.capability_version_id);
  if (detail.material_encounters?.length) query.set('batch_selection', `rerun-${detail.run_id}`);
  if (detail.material_encounter_id && detail.material_record_version_id) {
    query.set('encounter_id', detail.material_encounter_id);
    query.set('record_version_id', detail.material_record_version_id);
  }
  // The run form normalises this legacy URL parameter into its per-slot material collection,
  // then re-reads metadata. No scalar carried-file state or bypass remains.
  if (!detail.material_encounter_id && detail.material_file_id) query.set('file_id', detail.material_file_id);
  if (batchResultKind(detail) === 'table') query.set('from_run', detail.run_id);
  // Text or multiple files have no round-trip selection contract.
  return `/skills/${encodeURIComponent(skill)}/run${query.size ? `?${query}` : ''}`;
}
/** Use the centre's existing handoff; the run page validates the frozen versions and 300 limit. */
export function prepareRunAgain(detail: SkillRunDetail) {
  if (detail.material_encounters?.length) sessionStorage.setItem(`batch-check-selection:rerun-${detail.run_id}`,
    JSON.stringify(detail.material_encounters.map(({encounter_id, version_id}) => ({encounter_id, version_id}))));
}
export async function exportRunExcel(runId: string, batchKind: 'record' | 'table' | null) {
  let blob: Blob & {downloadFilename?: string};
  try { blob = await downloadResultView(runId); }
  catch (error) {
    if (!batchKind) throw error;
    blob = batchKind === 'record' ? await downloadBatchCheck(runId) : await downloadTableReview(runId);
  }
  downloadBlob(blob, blob.downloadFilename || (batchKind === 'record' ? '批量检查.xlsx' : batchKind === 'table' ? '表格审核结果.xlsx' : '结果.xlsx'));
}

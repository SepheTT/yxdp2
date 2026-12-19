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
  // `rerun` lets the run page move on to the version published now when this one has been replaced.
  if (detail.capability_version_id) { query.set('skill_version_id', detail.capability_version_id); query.set('rerun', '1'); }
  if (detail.material_encounters?.length) query.set('batch_selection', `rerun-${detail.run_id}`);
  if (detail.material_encounter_id && detail.material_record_version_id) {
    query.set('encounter_id', detail.material_encounter_id);
    query.set('record_version_id', detail.material_record_version_id);
  }
  // The run form normalises this legacy URL parameter into its per-slot material collection,
  // then re-reads metadata. No scalar carried-file state or bypass remains.
  if (!detail.material_encounter_id && detail.material_file_id) query.set('file_id', detail.material_file_id);
  if (batchResultKind(detail) === 'table') query.set('from_run', detail.run_id);
  if (detail.capability_version_id && Object.keys(runAgainValues(detail)).length) query.set('values_from', detail.run_id);
  // Text or multiple files have no round-trip selection contract.
  return `/skills/${encodeURIComponent(skill)}/run${query.size ? `?${query}` : ''}`;
}
/** Use the centre's existing handoff; the run page validates the frozen versions and 300 limit. */
export function prepareRunAgain(detail: SkillRunDetail) {
  if (detail.material_encounters?.length) sessionStorage.setItem(`batch-check-selection:rerun-${detail.run_id}`,
    JSON.stringify(detail.material_encounters.map(({encounter_id, version_id}) => ({encounter_id, version_id}))));
  const values = runAgainValues(detail);
  const skill = detail.capability_skill_id || detail.primary_skill_id || detail.skill_id;
  // The answers are a convenience: when they cannot be kept the run page simply opens empty.
  if (skill && detail.capability_version_id && Object.keys(values).length) {
    try {
      sessionStorage.setItem(RUN_AGAIN_VALUES + detail.run_id,
        JSON.stringify({skill_id: skill, version_id: detail.capability_version_id, values}));
    } catch { /* storage full or disabled */ }
  }
}
const RUN_AGAIN_VALUES = 'run-again-values:';
/** The filled-in answers of a run by question key; answers from details without keys are left out. */
export function runAgainValues(detail: Pick<SkillRunDetail, 'run_answers'>): Record<string, string> {
  return Object.fromEntries((detail.run_answers || [])
    .filter(answer => typeof answer.key === 'string' && answer.key && typeof answer.value === 'string')
    .map(answer => [answer.key as string, answer.value as string]));
}
/** The answers saved for this exact skill version, removed once read; anything else reads as none. */
export function takeRunAgainValues(runId: string, skillId: string | null | undefined,
  versionId: string | null | undefined): Record<string, string> | null {
  if (!skillId || !versionId) return null;
  try {
    const saved: unknown = JSON.parse(sessionStorage.getItem(RUN_AGAIN_VALUES + runId) || 'null');
    if (!saved || typeof saved !== 'object') return null;
    const {skill_id, version_id, values} = saved as {skill_id?: unknown; version_id?: unknown; values?: unknown};
    if (skill_id !== skillId || version_id !== versionId || !values || typeof values !== 'object' || Array.isArray(values)) return null;
    const answers = Object.fromEntries(Object.entries(values).filter(([, value]) => typeof value === 'string')) as Record<string, string>;
    sessionStorage.removeItem(RUN_AGAIN_VALUES + runId);
    return answers;
  } catch { return null; }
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

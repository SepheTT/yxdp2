import { BATCH_OBJECT_MAX, getPatientRecordEncounter, listPatientRecordEncounterVersions, listRunnableEncounters } from "@/lib/api";
import { patientRecordRunReady, patientRecordNotReadyReason } from "@/lib/patient-records";
import type { BatchResource } from "./batch-check-types";
import type { SelectedRecord } from "./RecordPicker";

/** Read the centre's handoff without consuming it; refresh and StrictMode must preserve it. */
export function readRunPreselection(fixed: BatchResource | null, key: string | null): BatchResource[] {
  if (fixed) return [fixed];
  if (!key) return [];
  const parsed: unknown = JSON.parse(sessionStorage.getItem(`batch-check-selection:${key}`) || "[]");
  if (!Array.isArray(parsed) || parsed.length > BATCH_OBJECT_MAX || parsed.some(row => !row || typeof row.encounter_id !== "string" || !row.encounter_id || typeof row.version_id !== "string" || !row.version_id)) {
    throw new Error("所选病历清单不可用，请重新选择（最多 300 份）。");
  }
  return [...new Map(parsed.map(row => [row.encounter_id, { encounter_id: row.encounter_id, version_id: row.version_id }])).values()];
}

/** Revalidate pinned versions and hydrate summaries using the host's batched latest-run projection. */
export async function hydrateRunPreselection(resources: BatchResource[], skillId: string): Promise<SelectedRecord[]> {
  if (!resources.length) return [];
  const needed = new Set(resources.map(row => row.encounter_id));
  const records = new Map<string, import("@/lib/api").PatientRecordEncounter>();
  let offset = 0;
  while (needed.size) {
    const result = await listRunnableEncounters({ skill_id: skillId }, { limit: 200, offset });
    result.items.forEach(row => { if (needed.delete(row.encounter_id)) records.set(row.encounter_id, row); });
    offset += result.items.length;
    if (!result.items.length || offset >= result.total) break;
  }
  const selected: SelectedRecord[] = [];
  // Bound concurrency; do not fire 300 requests at once on a centre handoff.
  for (let i = 0; i < resources.length; i += 10) {
    const group = await Promise.all(resources.slice(i, i + 10).map(async resource => {
      const record = records.get(resource.encounter_id) || await getPatientRecordEncounter(resource.encounter_id);
      const versions = await listPatientRecordEncounterVersions(resource.encounter_id);
      const version = versions.items.find(row => row.version_id === resource.version_id);
      if (!patientRecordRunReady(version)) throw new Error(`预选病历暂不可运行：${patientRecordNotReadyReason(version)}，请重新选择病历。`);
      return { ...resource, record, versionVisitDate: version?.visit_date, runReady: true };
    }));
    selected.push(...group);
  }
  return selected;
}

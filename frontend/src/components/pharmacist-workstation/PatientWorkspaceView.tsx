"use client";

import { useRouter } from "next/navigation";
import { useEffect, useMemo, useState } from "react";
import { getPatientRecordEncounter } from "@/lib/api";
import type { PatientRecordEncounter } from "@/lib/hospital-api";
import { getMedcaseWorkspace } from "@/lib/hospital-api";
import { patientRecordError } from "@/lib/patient-records";
import {
  parseWorkstationQuery, workstationPatientHref, workstationPatientKey, listWorkstationPatients, medcasePatient,
  scopeFilters, workstationListHref,
  WORKSTATION_PAGE_SIZE,
} from "@/lib/pharmacist-workstation";
import { PatientWorkspace } from "./PatientWorkspace";
import { useSkillLaunch, useWorkstationAccess, useWorkstationSkills } from "./use-workstation";
import styles from "./workstation.module.css";

type RailState = { owner: string; items: PatientRecordEncounter[]; loading: boolean; error: string };

/**
 * 患者工作台（/patient-workspace/[encounterId]）。
 *
 * 地址是唯一入口：刷新和分享链接都会经 getPatientRecordEncounter 重新取这份病历；
 * 左侧患者轨用列表页带来的筛选和页码，保证从这里返回时看到的是同一批患者。
 */
export function PatientWorkspaceView({ encounterId, search }: { encounterId: string; search: string }) {
  const router = useRouter();
  const query = useMemo(() => parseWorkstationQuery(search), [search]);
  const medcaseId = new URLSearchParams(search).get("medcase") || "";
  const { userKey, canWrite } = useWorkstationAccess();
  const [revision, setRevision] = useState(0);
  const skills = useWorkstationSkills(userKey, canWrite, revision);
  const { actionError, setActionError, launchSkill } = useSkillLaunch(canWrite);
  const [patient, setPatient] = useState<PatientRecordEncounter | null>(null);
  const [loading, setLoading] = useState(true);
  const [error, setError] = useState("");
  const [rail, setRail] = useState<RailState>({ owner: "", items: [], loading: true, error: "" });
  const filters = useMemo(() => scopeFilters(query.scope), [query]);

  useEffect(() => {
    let live = true;
    setLoading(true); setError("");
    const request = medcaseId ? Promise.all([
      getPatientRecordEncounter(encounterId), getMedcaseWorkspace(medcaseId),
    ]).then(([value, workspace]) => {
      if (workspace.record.encounter_id !== encounterId || !workspace.record.version_id) {
        throw new Error("这份病案的读入状态已变化，请返回列表重新打开。");
      }
      const source = medcasePatient({ ...workspace.medcase, ...workspace.summary });
      return { ...value, medcase_id: medcaseId, display_summary: source.display_summary,
        encounter_time: source.encounter_time, identifier_summary: source.identifier_summary,
        clinical_context: source.clinical_context, read_state: source.read_state,
        default_readable_version_id: source.default_readable_version_id, default_run_ready: source.default_run_ready };
    }) : getPatientRecordEncounter(encounterId);
    void request.then((value) => {
      if (!live) return;
      setPatient(value); setLoading(false);
    }).catch((reason) => {
      if (!live) return;
      setPatient(null); setLoading(false); setError(patientRecordError(reason));
    });
    return () => { live = false; };
  }, [encounterId, medcaseId, revision]);

  useEffect(() => {
    let live = true;
    if (!userKey) return;
    setRail((previous) => previous.owner === userKey
      ? { ...previous, loading: true, error: "" }
      : { owner: userKey, items: [], loading: true, error: "" });
    void listWorkstationPatients(filters, query.page, WORKSTATION_PAGE_SIZE).then((result) => {
      if (live) setRail({ owner: userKey, items: result.items, loading: false, error: "" });
    }).catch((reason) => {
      if (live) setRail({ owner: userKey, items: [], loading: false, error: patientRecordError(reason) });
    });
    return () => { live = false; };
  }, [userKey, revision, query.page, filters]);

  const listHref = workstationListHref(query);
  const back = <button type="button" className={styles.backBtn} onClick={() => router.push(listHref)}>返回列表</button>;

  if (loading) return <div className={styles.root}>
    <p role="status" className={styles.message}>正在加载病历…</p>
  </div>;
  if (!patient) return <div className={styles.root}>
    <p role="alert" className={styles.message}>{error || "未找到这份病历，可能已删除或当前账号无权查看。"}{back}</p>
  </div>;

  // 深链进来的患者可能不在列表页那一页里，仍要出现在左轨并能返回列表。
  const railItems = rail.items.some((item) => medcaseId
    ? workstationPatientKey(item) === workstationPatientKey(patient)
    : item.encounter_id === patient.encounter_id)
    ? rail.items
    : [patient, ...rail.items];

  return <div className={styles.root}>
    <PatientWorkspace patient={patient} patients={railItems} owner={userKey}
      onSelect={(next) => router.replace(workstationPatientHref(next, query))}
      onBack={() => router.push(listHref)} onRefresh={() => setRevision((value) => value + 1)} refresh={revision}
      canWrite={canWrite} skillById={skills.skillById} encounterSkillIds={skills.encounterSkillIds}
      onRunAgent={(skill) => {
        const version = patient.default_readable_version_id;
        if (!version) { setActionError("这份病历还没有可运行的版本。"); return; }
        launchSkill(skill, [{ encounter_id: patient.encounter_id, version_id: version }]);
      }} actionError={actionError} />
  </div>;
}

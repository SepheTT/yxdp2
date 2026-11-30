import { type SkillItem } from "./api";
import type { PatientRecordEncounter } from "@/lib/hospital-api";
import { listMedcases, type MedcaseRecord } from "@/lib/hospital-api";

export type PatientScope = {
  department: string;
  disease: string;
  query: string;
  admission: string;
  readiness: "all" | "ready" | "pending";
};

export const EMPTY_PATIENT_SCOPE: PatientScope = {
  department: "", disease: "", query: "", admission: "", readiness: "all",
};

export const WORKSTATION_LIST_PATH = "/pharmacist-workstation";
export const PATIENT_WORKSPACE_PATH = "/patient-workspace";
/** 列表页和患者工作台左轨共用同一页大小，两边看到的是同一批患者。 */
export const WORKSTATION_PAGE_SIZE = 9;

/** 一次运行的患者快照：病历 id + 版本 id，两者不可拆开。 */
export type PatientSelection = { encounter_id: string; version_id: string };
export type WorkstationPatient = PatientRecordEncounter & { medcase_id: string };

/** 主数据决定展示范围，读入状态只提供当前账号可运行的精确副本。 */
export function medcasePatient(row: MedcaseRecord): WorkstationPatient {
  const state = row.read_state;
  const ready = Boolean(state?.encounter_id && state.version_id);
  return {
    medcase_id: row.id,
    // 未读入条目没有就诊 id；此键仅用于展示，不能进入运行入口。
    encounter_id: state?.encounter_id || `medcase:${row.id}`,
    uploaded_by: row.userid || "", hospital: null, source: "院内病案",
    display_summary: row.patient_name, encounter_time: row.visit_date, created_at: row.created_at || "",
    revision: 0, identifier_summary: [
      ...(row.mc_code ? [{ identifier_type: "medical_record_no", raw_value: row.mc_code }] : []),
      ...(row.visit_number ? [{ identifier_type: "visit_no", raw_value: row.visit_number }] : []),
      ...(row.patient_code ? [{ identifier_type: "patient_no", raw_value: row.patient_code }] : []),
    ],
    latest_active_version_id: state?.version_id || null, default_readable_version_id: state?.version_id || null,
    default_run_ready: ready, read_state: state, version_count: ready ? 1 : 0,
    active_version_count: ready ? 1 : 0, voided_version_count: 0, voided: false,
    clinical_context: {
      department: row.department, sex: row.gender, age: row.age,
      diagnoses: row.diagnosis ? [row.diagnosis] : [], bed_no: row.bed_number,
      admission_status: row.admission_status,
    },
  };
}

export function workstationPatientKey(patient: PatientRecordEncounter): string {
  return (patient as Partial<WorkstationPatient>).medcase_id || patient.encounter_id;
}

export async function listWorkstationPatients(filters: Record<string, string | number>, page: number, pageSize: number) {
  const result = await listMedcases({ ...filters, page, page_size: pageSize, order_by: "created_at", order_dir: "desc" });
  return { items: result.items.map(medcasePatient), total: result.total };
}

export function workstationPatientHref(patient: PatientRecordEncounter, query: WorkstationQuery): string {
  const medcaseId = (patient as Partial<WorkstationPatient>).medcase_id;
  return medcaseId && !patientIsReady(patient)
    ? `/med-cases?id=${encodeURIComponent(medcaseId)}`
    : patientWorkspaceHref(patient.encounter_id, query, medcaseId);
}

/** 列表页与患者工作台共用的地址状态：同一份筛选、同一页。 */
export type WorkstationQuery = { scope: PatientScope; page: number };

export function patientIsReady(patient: PatientRecordEncounter): boolean {
  return !patient.voided && patient.default_run_ready === true && Boolean(patient.default_readable_version_id);
}

export function isAgentGroup(skill: SkillItem): boolean {
  return skill.skill_kind === "workflow";
}

/** 筛选由服务端求值，分页和计数才会一致。 */
export function scopeFilters(scope: PatientScope): Record<string, string | number> {
  const filters: Record<string, string | number> = {};
  const query = scope.query.trim();
  if (query) filters.q = query;
  if (scope.readiness === "ready") filters.read_status = "read";
  if (scope.readiness === "pending") filters.read_status = "unread";
  if (scope.department) filters.department = scope.department;
  if (scope.disease) filters.diagnosis = scope.disease;
  if (scope.admission) filters.admission = scope.admission;
  return filters;
}

export function parseWorkstationQuery(search: string): WorkstationQuery {
  const params = new URLSearchParams(search);
  const readiness = params.get("readiness");
  return {
    scope: {
      department: params.get("dept") || "",
      disease: params.get("disease") || "",
      query: params.get("q") || "",
      admission: params.get("admission") || "",
      readiness: readiness === "ready" || readiness === "pending" ? readiness : "all",
    },
    page: Math.max(1, Number(params.get("page")) || 1),
  };
}

/** 只写非默认值，地址可读也可直接分享。 */
export function workstationQueryString(query: WorkstationQuery, withPage = true): string {
  const params = new URLSearchParams();
  const { scope } = query;
  if (scope.department) params.set("dept", scope.department);
  if (scope.disease) params.set("disease", scope.disease);
  if (scope.query.trim()) params.set("q", scope.query.trim());
  if (scope.admission) params.set("admission", scope.admission);
  if (scope.readiness !== "all") params.set("readiness", scope.readiness);
  if (withPage && query.page > 1) params.set("page", String(query.page));
  return params.toString();
}

export function workstationListHref(query: WorkstationQuery): string {
  const search = workstationQueryString(query);
  return search ? `${WORKSTATION_LIST_PATH}?${search}` : WORKSTATION_LIST_PATH;
}

export function patientWorkspaceHref(encounterId: string, query: WorkstationQuery, medcaseId?: string): string {
  const params = new URLSearchParams(workstationQueryString(query));
  if (medcaseId) params.set("medcase", medcaseId);
  const search = params.toString();
  const base = `${PATIENT_WORKSPACE_PATH}/${encodeURIComponent(encounterId)}`;
  return search ? `${base}?${search}` : base;
}

export function scopeTaskInput(scope: PatientScope): string {
  const labels: Record<string, string> = { inpatient: "在院", discharged: "已出院", outpatient: "门诊" };
  const admission = labels[scope.admission];
  return ["请按以下范围查询本次执行时的院内患者，再执行所选任务：",
    `科室：${scope.department || "不限"}`,
    `疾病：${scope.disease || "不限"}`,
    `就诊状态：${admission || "不限"}`,
    ...(scope.query.trim() ? [`患者检索词：${scope.query.trim()}`] : []),
    `病历准备情况：${{ all: "不限", ready: "仅可运行", pending: "仅待就绪" }[scope.readiness]}`,
    "此范围是任务输入要求。若无法查询患者或核实筛选条件，请报告未执行的原因，不要推测患者数据。",
  ].join("\n");
}

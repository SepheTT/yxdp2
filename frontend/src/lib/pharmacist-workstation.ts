import type { PatientRecordEncounter, SkillItem } from "./api";
import { patientRecordDisplay } from "./patient-records";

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

export function patientIsReady(patient: PatientRecordEncounter): boolean {
  return !patient.voided && patient.default_run_ready === true && Boolean(patient.default_readable_version_id);
}

export function patientMatchesScope(patient: PatientRecordEncounter, scope: PatientScope): boolean {
  const context = patient.clinical_context;
  if (scope.department && context?.department?.trim() !== scope.department) return false;
  if (scope.disease && !context?.diagnoses?.some((value) => value.trim() === scope.disease)) return false;
  if (scope.admission && context?.admission_status !== scope.admission) return false;
  if (scope.readiness === "ready" && !patientIsReady(patient)) return false;
  if (scope.readiness === "pending" && patientIsReady(patient)) return false;
  const text = [patientRecordDisplay(patient).title,
    ...patient.identifier_summary.map((item) => item.raw_value), context?.department,
    context?.ward, context?.bed_no, ...(context?.diagnoses ?? [])].join(" ").toLocaleLowerCase();
  return text.includes(scope.query.trim().toLocaleLowerCase());
}

export function isAgentGroup(skill: SkillItem): boolean {
  return skill.skill_kind === "workflow";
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

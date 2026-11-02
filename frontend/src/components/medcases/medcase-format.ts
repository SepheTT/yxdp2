/** 病案列表的展示口径（工作台与批量提交弹窗共用）。 */
import type { MedcaseRecord } from "@/lib/api";

export const medcaseCode = (row: MedcaseRecord) => row.mc_code || row.patient_code || "";

export const visitTypeLabel = (value: number) =>
  (value === 2 ? "住院" : value === 1 ? "门诊" : "-");

/** 病案列表的展示口径（工作台与批量提交弹窗共用）。 */
import type { MedcaseReadState, MedcaseRecord } from "@/lib/hospital-api";

export const hasUsableMedcaseVersion = (row: MedcaseRecord) =>
  Boolean(row.read_state?.version_id && row.read_state.encounter_id);

export const MEDCASE_ACTIVE_READ_LABELS: Readonly<Record<string, string>> = {
  submitting: "等待提交",
  submission_unknown: "提交结果待核实",
  waiting_remote: "等待导入",
  waiting_source: "等待病案数据",
  queued: "等待读入",
  running: "正在读入",
  waiting_processing: "等待整理",
  processing: "正在整理",
};

/**
 * 读入状态的全量文案：病历管理、患者工作台共用一套说法，
 * 免得同一个病案在两处显示成两种状态。
 */
export const MEDCASE_READ_STATUS_LABELS: Readonly<Record<string, string>> = {
  ...MEDCASE_ACTIVE_READ_LABELS,
  succeeded: "已读入",
  needs_manual: "待人工处理",
  failed: "读入失败",
  import_failed: "导入未成功",
  cancelled: "已取消",
  paused: "自动读入已暂停",
  voided: "读入版本已作废",
  unread: "尚未读入",
  not_ready: "尚未就绪",
};

export const medcaseReadStatusLabel = (status?: string | null) =>
  MEDCASE_READ_STATUS_LABELS[status ?? "unread"] ?? "尚未读入";

/**
 * 患者工作台的状态徽标：读入状态优先，和病历管理同一套说法。
 * 没有读入状态（不是院内病案来源的病历）时退回「有没有可运行版本」的判断。
 */
export function patientReadBadge(
  readState: Pick<MedcaseReadState, "status" | "using_previous"> | null | undefined,
  ready: boolean,
): { label: string; ok: boolean; usingPrevious: boolean } {
  if (!readState) {
    return { label: ready ? "病历已就绪" : "病历待就绪", ok: ready, usingPrevious: false };
  }
  return {
    label: medcaseReadStatusLabel(readState.status),
    ok: readState.status === "succeeded",
    usingPrevious: Boolean(readState.using_previous),
  };
}

/** 读入尚未完成（不含已读入）：用于「这行还没备好」的判断。 */
export const medcaseReadIncomplete = (status?: string | null) =>
  (status ?? "unread") !== "succeeded";

export const isMedcaseReadActive = (row: MedcaseRecord) =>
  Object.prototype.hasOwnProperty.call(MEDCASE_ACTIVE_READ_LABELS, row.read_state?.status ?? "");

export const medcaseCode = (row: MedcaseRecord) => row.mc_code || row.patient_code || "";

export const visitTypeLabel = (value: number) =>
  (value === 2 ? "住院" : value === 1 ? "门诊" : "-");

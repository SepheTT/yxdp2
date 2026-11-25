import type { PatientRecordEncounter, PatientRecordVersion } from "./api";

export const PATIENT_RECORD_FACTS_NOT_READY = "病历分类信息还在整理，完成后再运行";
export const PATIENT_RECORD_FACTS_PAUSED = "分类信息已暂停整理，此技能需要分类信息，请改用只读原文的版本";
export function patientRecordFactsPausedNotice(notice?: string | null): string {
  return notice && !notice.startsWith("分类信息整理已停用")
    ? notice : "这份病历没有整理成用药等分类明细，可先查看原件。";
}
export const EMPTY_HIS_MESSAGE = "HIS 中这次就诊没有病历内容";

export function patientRecordHasEmptySource(version?: Pick<PatientRecordVersion, "processing"> | null): boolean {
  const recognition = version?.processing?.recognition;
  return recognition?.empty_source === true || recognition?.total_details === 0;
}

export function patientRecordNotReadyReason(version?: Pick<PatientRecordVersion, "processing"> | null): string {
  if (patientRecordHasEmptySource(version)) return EMPTY_HIS_MESSAGE;
  const classification = version?.processing?.classification;
  if (classification?.status === "paused") {
    if (version?.processing?.directory?.status === "complete" && classification.run_ready === false)
      return "病历暂不可运行，请查看详情";
    return "文书目录还在整理，完成后可运行";
  }
  return classification && classification.status !== "unavailable"
    ? PATIENT_RECORD_FACTS_NOT_READY : "病历还在整理，完成后可运行";
}
export function patientRecordRunReady(version: PatientRecordVersion | null | undefined): boolean {
  const classification = version?.processing?.classification;
  return version?.status === "active" && (classification?.run_ready ?? classification?.has_published) === true;
}

export type RecordStatus = "active" | "voided";
export function canWritePatientRecords(
  user: { role: string; access_profile: string } | null | undefined,
): boolean {
  return (
    user?.access_profile !== "chat_first" && (user?.role === "member" || user?.role === "admin")
  );
}
export function canManagePatientRecord(
  user: { role: string; access_profile: string; user_id?: string } | null | undefined,
  record: { uploaded_by: string } | null | undefined,
): boolean {
  return Boolean(record && canWritePatientRecords(user) &&
    (user?.role === "admin" || (user?.user_id && user.user_id === record.uploaded_by)));
}
export type IdentityField =
  | "hospital"
  | "source"
  | "name"
  | "medical_record_no"
  | "inpatient_no"
  | "admission_count"
  | "outpatient_no"
  | "national_id"
  | "admission_date"
  | "manual_no";
export type IdentityCandidate = {
  candidate_id: string;
  field: IdentityField;
  value: string;
  snippet: string;
  page_no: number | null;
  locator?: { kind: "snapshot_field"; version_id: string; snapshot_sha256: string; json_pointer: string };
  locations?: { bbox: number[]; coordinate_space: string }[];
  page_geometry?: { width: number; height: number; rotation_matrix?: number[] } | null;
};
export type IdentityValue = { field: IdentityField; value: string; candidate_id?: string | null };
export type BasisChoice = "" | "correction" | "supplement" | "other";

export const NUMBER_FIELDS: IdentityField[] = [
  "medical_record_no",
  "inpatient_no",
  "admission_count",
  "outpatient_no",
  "national_id",
  "manual_no",
];
export const FIELD_LABEL: Record<IdentityField, string> = {
  hospital: "医院",
  source: "来源",
  name: "姓名",
  medical_record_no: "病案号",
  inpatient_no: "住院号",
  admission_count: "住院次数",
  outpatient_no: "门诊号",
  national_id: "身份证号",
  admission_date: "入院日期",
  manual_no: "其他号码",
};
export const BASIS_TEXT = {
  correction: "识别有误，已按原件更正",
  supplement: "补充未识别到的号码",
} as const;

export function identifierExcerpt(value: string, field?: string): string {
  return field === "national_id" && value.length > 8
    ? `${value.slice(0, 3)}…${value.slice(-4)}` : value;
}

/** One entry per distinct number: each version's confirmation stores its own copy. */
export function uniqueIdentifiers<T extends { identifier_type: string; raw_value: string }>(items: T[]): T[] {
  const seen = new Set<string>();
  return items.filter((item) => {
    const key = `${item.identifier_type}\u0000${item.raw_value.trim()}`;
    if (seen.has(key)) return false;
    seen.add(key);
    return true;
  });
}

export function encounterLocationValues(
  encounter: Partial<Pick<PatientRecordEncounter, "hospital" | "source" | "hospital_values" | "source_values">>,
  field: "hospital" | "source",
): string[] {
  const values = encounter[`${field}_values`];
  return [...new Set((values?.length ? values : [encounter[field]])
    .map((value) => value?.trim()).filter((value): value is string => Boolean(value)))];
}

export function encounterLocationDisplay(encounter: Parameters<typeof encounterLocationValues>[0]): string {
  const hospitals = encounterLocationValues(encounter, "hospital");
  const sources = encounterLocationValues(encounter, "source").filter((value) => !hospitals.includes(value));
  return [hospitals.join("、"), sources.join("、")].filter(Boolean).join(" / ");
}

export function patientRecordDate(value: string | null | undefined): string {
  if (!value) return "";
  const date = /^(\d{4})-(\d{2})-(\d{2})/.exec(value);
  return date ? `${date[1]}年${date[2]}月${date[3]}日` : value;
}

export function patientRecordUploadTime(value: string): string {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? patientRecordDate(value) : new Intl.DateTimeFormat("zh-CN", {
    year: "numeric", month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit",
  }).format(date);
}

export function patientRecordEncounterLabel(record: {
  identifiers?: { identifier_type: string; raw_value: string }[];
  identifier_summary?: { identifier_type: string; raw_value: string }[];
  hospital?: string | null; source?: string | null;
  hospital_values?: string[]; source_values?: string[]; encounter_time?: string | null;
}): string {
  const hospital = encounterLocationValues(record, "hospital").join("、");
  const source = encounterLocationValues(record, "source").join("、");
  const location = hospital || (source ? `来源 ${source}` : "");
  const identifiers = uniqueIdentifiers(record.identifiers ?? record.identifier_summary ?? []);
  const ordered = [...identifiers].sort((a, b) =>
    NUMBER_FIELDS.indexOf(a.identifier_type as IdentityField) - NUMBER_FIELDS.indexOf(b.identifier_type as IdentityField));
  const seen = new Set<string>();
  const numbers = ordered.filter((item) => NUMBER_FIELDS.includes(item.identifier_type as IdentityField))
    .map((item) => {
      const value = item.raw_value.trim();
      if (!value || seen.has(value)) return "";
      seen.add(value);
      return item.identifier_type === "admission_count" ? `第 ${value} 次住院`
        : `${FIELD_LABEL[item.identifier_type as IdentityField]} ${identifierExcerpt(value, item.identifier_type)}`;
    }).filter(Boolean);
  const date = patientRecordDate(record.encounter_time);
  return [location, ...numbers, date ? `${date} 入院` : ""].filter(Boolean).join(" · ") || "病历记录";
}

export function patientRecordDisplay(encounter: PatientRecordEncounter, showLocation: boolean | "header" = true): {
  title: string;
  subtitle: string;
} {
  const hospital = showLocation === "header" ? encounter.header_location ?? encounterLocationDisplay(encounter)
    : showLocation ? encounterLocationDisplay(encounter) : "";
  const medicalRecordNo = encounter.identifier_summary.find(
    (item) => item.identifier_type === "medical_record_no",
  )?.raw_value;
  const number = medicalRecordNo ? `病案号 ${medicalRecordNo}` : undefined;
  const name = encounter.display_summary?.trim();
  if (name) return { title: name, subtitle: [number, hospital].filter(Boolean).join(" · ") };
  const fallback = encounter.identifier_summary.find((item) =>
    NUMBER_FIELDS.includes(item.identifier_type as IdentityField),
  );
  const identifier =
    number ||
    (fallback
      ? `${FIELD_LABEL[fallback.identifier_type as IdentityField]} ${identifierExcerpt(fallback.raw_value, fallback.identifier_type)}`
      : "病历记录");
  return { title: [identifier, hospital].filter(Boolean).join(" · "), subtitle: "" };
}

export const ONLY_ACTIVE_VERSION_VOID_DESCRIPTION =
  "这是唯一的有效版本，作废后这份病历会从列表中隐藏，原件和处理结果会保留，可在“已作废”中恢复。";

export function voidVersionDescription(versionNo: number, activeVersionCount: number): string {
  return activeVersionCount <= 1
    ? ONLY_ACTIVE_VERSION_VOID_DESCRIPTION
    : `仅作废第 ${versionNo} 版，其他有效版本仍可使用。原件和处理结果保留，可在“已作废”中恢复。`;
}

export function versionStatusLabel(version: PatientRecordVersion): string {
  if (version.status === "voided") return "已作废";
  if (version.source_kind === "mda_medcase") {
    if (patientRecordHasEmptySource(version)) return EMPTY_HIS_MESSAGE;
    if (!version.encounter_id) return "待确认身份";
    const status = version.processing?.recognition?.status ?? version.processing_status;
    if (version.is_readable) return "可查阅 · 可问答与检查";
    return status === "success" ? "转录已完成，目录整理中" : status === "failed" ? "转录失败" : "等待转录";
  }
  const recognition = version.processing?.recognition?.status ?? version.processing_status;
  if (recognition === "failed" || recognition === "missing") return "识别未完成";
  if (recognition === "queued" || recognition === "running") return "正在识别";
  if (recognition === "partial") return "部分页面已识别";
  if (recognition === "success") {
    const classification = version.processing?.classification?.status;
    if (classification === "published") return "分析就绪";
    if (classification === "running" || classification === "pending") return "正在分析";
    if (classification === "paused" && version.processing?.classification?.run_ready) return "可运行（分类信息已暂停）";
    return "原件可查看";
  }
  return version.encounter_id ? "原件已接收" : "待确认身份";
}

export function voidVersionSummary(version: PatientRecordVersion, versions: PatientRecordVersion[]): string {
  const others = versions.filter((item) => item.version_id !== version.version_id && item.status === "active");
  if (!others.length) return ONLY_ACTIVE_VERSION_VOID_DESCRIPTION;
  const sameRecord = others.filter((item) => item.encounter_id === version.encounter_id);
  const left = sameRecord.length
    ? `第 ${sameRecord.map((item) => item.upload_sequence).sort((a, b) => a - b).join("、")} 版仍可使用`
    : "其他有效版本仍可使用";
  return `仅作废第 ${version.upload_sequence} 版，${left}。原件和处理结果保留，可在“已作废”中恢复。`;
}

export function groupedCandidates(
  candidates: IdentityCandidate[],
): Map<IdentityField, IdentityCandidate[]> {
  const groups = new Map<IdentityField, IdentityCandidate[]>();
  for (const candidate of candidates) {
    const values = groups.get(candidate.field) ?? [];
    if (!values.some((item) => item.candidate_id === candidate.candidate_id))
      values.push(candidate);
    groups.set(candidate.field, values);
  }
  return groups;
}

/** Convert parser-owned page coordinates to percentages of the rendered page. */
export function candidateBox(
  candidate: IdentityCandidate | null | undefined,
): [number, number, number, number] | null {
  const location = candidate?.locations?.find((item) => item.bbox?.length === 4);
  const geometry = candidate?.page_geometry;
  if (!location || !geometry || geometry.width <= 0 || geometry.height <= 0) return null;
  const [x0, y0, x1, y1] = location.bbox;
  if (![x0, y0, x1, y1].every(Number.isFinite)) return null;
  if (location.coordinate_space === "mineru_normalized_1000")
    return [x0 / 10, y0 / 10, (x1 - x0) / 10, (y1 - y0) / 10];
  if (location.coordinate_space !== "pymupdf_points") return null;
  const [a, b, c, d, e, f] =
    geometry.rotation_matrix?.length === 6 ? geometry.rotation_matrix : [1, 0, 0, 1, 0, 0];
  const points = [
    [x0, y0],
    [x0, y1],
    [x1, y0],
    [x1, y1],
  ].map(([x, y]) => [a * x + c * y + e, b * x + d * y + f]);
  const xs = points.map(([x]) => x),
    ys = points.map(([, y]) => y);
  const left = (Math.min(...xs) / geometry.width) * 100,
    top = (Math.min(...ys) / geometry.height) * 100;
  const width = ((Math.max(...xs) - Math.min(...xs)) / geometry.width) * 100;
  const height = ((Math.max(...ys) - Math.min(...ys)) / geometry.height) * 100;
  return [left, top, width, height];
}

export function initialCandidateSelection(candidates: IdentityCandidate[]): Record<string, string> {
  const result: Record<string, string> = {};
  for (const [field, group] of groupedCandidates(candidates)) {
    if (new Set(group.map((item) => item.value)).size === 1) result[field] = group[0].candidate_id;
  }
  return result;
}

export function buildIdentityValues(
  candidates: IdentityCandidate[],
  selection: Record<string, string>,
  edits: Record<string, string>,
  manual: IdentityValue[],
): IdentityValue[] {
  const selected = Object.entries(selection).flatMap(([field, id]) => {
    const candidate = candidates.find((item) => item.candidate_id === id && item.field === field);
    if (!candidate) return [];
    // Keep the recognized bytes when unchanged. The confirmation API compares
    // against the original candidate, including OCR whitespace.
    const edit = edits[field];
    const value = edit === undefined || edit.trim() === candidate.value.trim() ? candidate.value : edit.trim();
    return value.trim() ? [{ field: candidate.field, value, candidate_id: candidate.candidate_id }] : [];
  });
  return [
    ...selected,
    ...manual
      .filter((item) => item.value.trim())
      .map((item) => ({ ...item, value: item.value.trim() })),
  ];
}

export function needsModificationBasis(
  candidates: IdentityCandidate[],
  values: IdentityValue[],
): boolean {
  return values.some(
    (value) =>
      !value.candidate_id ||
      candidates.find((candidate) => candidate.candidate_id === value.candidate_id && candidate.field === value.field)?.value !==
        value.value,
  );
}

export function modificationBasis(choice: BasisChoice, other: string): string | undefined {
  return choice === "other" ? other.trim() || undefined : choice ? BASIS_TEXT[choice] : undefined;
}

export type RecordFilters = {
  tab?: "his";
  hisPage?: number;
  status: RecordStatus;
  processing: "all" | "pending" | "received";
  page: number;
  uploader: string;
  qref: string;
};
export function parseRecordFilters(search: string): RecordFilters {
  const params = new URLSearchParams(search);
  const page = Number(params.get("page"));
  const hisPage = Number(params.get("hisPage"));
  return {
    ...(params.get("tab") === "his" ? { tab: "his" as const } : {}),
    ...(Number.isSafeInteger(hisPage) && hisPage > 1 ? { hisPage } : {}),
    status: params.get("status") === "voided" ? "voided" : "active",
    processing:
      params.get("processing") === "pending"
        ? "pending"
        : params.get("processing") === "received"
          ? "received"
          : "all",
    page: Number.isSafeInteger(page) && page > 0 ? page : 1,
    uploader: params.get("uploader") ?? "",
    qref: params.get("qref") ?? "",
  };
}
export function recordFilterUrl(filters: RecordFilters): string {
  const params = new URLSearchParams();
  if (filters.tab === "his") params.set("tab", "his");
  if (filters.hisPage && filters.hisPage > 1) params.set("hisPage", String(filters.hisPage));
  if (filters.status !== "active") params.set("status", filters.status);
  if (filters.processing !== "all") params.set("processing", filters.processing);
  if (filters.page > 1) params.set("page", String(filters.page));
  if (filters.uploader) params.set("uploader", filters.uploader);
  if (filters.qref) params.set("qref", filters.qref);
  const query = params.toString();
  return `/patient-records${query ? `?${query}` : ""}`;
}
export function safeListReturn(value: string | null): string {
  if (!value?.startsWith("/patient-records") || value.startsWith("//")) return "/patient-records";
  const url = new URL(value, "http://local");
  return url.pathname === "/patient-records"
    ? recordFilterUrl(parseRecordFilters(url.search))
    : "/patient-records";
}

export function patientRecordError(error: unknown): string {
  const status =
    typeof error === "object" && error !== null && "status" in error ? Number(error.status) : 0;
  const detail =
    typeof error === "object" && error !== null && "detail" in error ? String(error.detail) : "";
  if (detail.includes("patient_record_initial_delivery_target_exceeded"))
    return "本次用药条目较多，改为编号索引后仍超出读取容量。请按具体药名或药类拆开提问。";
  if ((typeof error === "object" && error !== null && "error_code" in error && error.error_code === "PATIENT_RECORD_FACTS_NOT_READY") ||
      detail.includes("PATIENT_RECORD_FACTS_NOT_READY") ||
      (typeof error === "object" && error !== null && "detail" in error &&
       typeof error.detail === "object" && error.detail !== null && "code" in error.detail &&
       error.detail.code === "PATIENT_RECORD_FACTS_NOT_READY")) return patientRecordNotReadyReason();
  if ((typeof error === "object" && error !== null && "error_code" in error && error.error_code === "PATIENT_RECORD_FACTS_PAUSED") ||
      detail.includes("PATIENT_RECORD_FACTS_PAUSED") ||
      (typeof error === "object" && error !== null && "detail" in error &&
       typeof error.detail === "object" && error.detail !== null && "code" in error.detail &&
       error.detail.code === "PATIENT_RECORD_FACTS_PAUSED")) return PATIENT_RECORD_FACTS_PAUSED;
  if (status === 409) return "内容已被更新，请刷新后重试";
  if (status === 403) return "没有权限执行此操作";
  if (status === 404) return "病历或原件未找到，请返回列表刷新";
  if (status === 413 || detail.includes("FILE_TOO_LARGE"))
    return "PDF 超过上传大小限制，请选择较小的文件";
  if (detail.includes("PDF_REQUIRED") || detail.includes("INVALID_PDF"))
    return "请选择有效的 PDF 文件";
  if (status === 422) return "填写的信息无法保存，请核对号码和修改依据后重试";
  return "操作没有完成，请稍后重试";
}


export function patientRecordReadTime(value: string | null | undefined): string {
  if (!value) return "未提供";
  const date = new Date(value);
  if (Number.isNaN(date.getTime())) return "未提供";
  const parts = new Intl.DateTimeFormat("zh-CN", { timeZone: "Asia/Shanghai", month: "numeric",
    day: "numeric", hour: "2-digit", minute: "2-digit", hourCycle: "h23" }).formatToParts(date);
  const get = (key: string) => parts.find(p => p.type === key)?.value ?? "";
  return `${get("month")}月${get("day")}日 ${get("hour")}:${get("minute")}`;
}

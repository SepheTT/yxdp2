export const HIS_FIELD_LABELS: Readonly<Record<string, string>> = {
  name: '名称', diagnosis: '诊断', summary: '病案摘要', department: '科室',
  admission_date: '入院日期', discharge_date: '出院日期', patient_name: '姓名',
  age: '年龄', gender: '性别', height: '身高', weight: '体重', bed_number: '床号',
  drug_name: '药品名称', dose: '剂量', unit: '单位', order_type: '医嘱类型',
  result: '结果', value: '记录值', sampling_time: '采样时间', report_time: '报告时间',
  route: '给药途径', frequency: '频次',
  start_time: '开始日期', stop_time: '结束日期', event_time_raw: '源事件日期',
  execution_date: '源事件日期', order_start_date: '医嘱开始日期',
  order_end_date: '医嘱结束日期', treatment_name: '治疗名称', treatment_type: '治疗类型',
};

/** Render a verbatim HIS field excerpt without changing the saved citation. */
export function formatRecordFieldExcerpt(quote: string): string {
  const excerpt = quote.trim();
  const field = /^(?:"([a-z][a-z_0-9]*)")\s*:\s*("(?:[^"\\]|\\.)*"|-?\d+(?:\.\d+)?)$/s
    .exec(excerpt.startsWith('{') && excerpt.endsWith('}') ? excerpt.slice(1, -1).trim()
      : excerpt.replace(/,$/, '').trimEnd());
  if (!field || !Object.prototype.hasOwnProperty.call(HIS_FIELD_LABELS, field[1])) return quote;
  try {
    const value: unknown = JSON.parse(field[2]);
    return `${HIS_FIELD_LABELS[field[1]]}：${typeof value === 'string' ? value : field[2]}`;
  } catch {
    return quote;
  }
}

const RECORD_SECTION_LABELS: Readonly<Record<string, string>> = {
  CHIEF_COMPLAINT: "主诉", PRESENT_ILLNESS: "现病史", PAST_HISTORY: "既往史",
  PERSONAL_HISTORY: "个人史", FAMILY_HISTORY: "家族史", PRELIMINARY_DIAGNOSIS: "初步诊断",
  PHYSICAL_EXAMINATION: "体格检查", ADMISSION_DIAGNOSIS: "入院诊断",
  DISCHARGE_DIAGNOSIS: "出院诊断", ALLERGIC_HISTORY: "过敏史",
};

export function recordFieldValue(value: string | null | undefined): string {
  const text = value?.trim();
  return text && text !== "缺" && text !== "未记录" ? text : "";
}

export function recordFactName(value: string, documentType?: string, narrative = false): string {
  const match = /^(?:(.*?)\s*·\s*)?([A-Z][A-Z_0-9]+)$/.exec(value);
  if (!match) return value;
  return RECORD_SECTION_LABELS[match[2]] || (narrative ? documentType || match[1] || "记录内容" : value);
}

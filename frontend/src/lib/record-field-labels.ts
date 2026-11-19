export const HIS_FIELD_LABELS: Readonly<Record<string, string>> = {
  name: '名称', diagnosis: '诊断', summary: '病案摘要', department: '科室',
  admission_date: '入院日期', discharge_date: '出院日期', patient_name: '姓名',
  age: '年龄', gender: '性别', height: '身高', weight: '体重', bed_number: '床号',
  drug_name: '药品名称', dose: '剂量', route: '给药途径', frequency: '频次',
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

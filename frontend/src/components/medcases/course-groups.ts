/**
 * 病程页签的分组口径：入院记录等正文在库里按数据类别拆成多条，
 * 这里按类别聚成小节，供详情页显示二级标题。
 */
import type { MedcaseClinicalItem } from "@/lib/hospital-api";

/** 入院记录正文的常规书写顺序；未知类别排在最后，保持后端返回顺序。 */
const COURSE_TYPE_ORDER = [
  "BASIC_INFO",
  "CHIEF_COMPLAINT",
  "PRESENT_ILLNESS_HISTORY",
  "PAST_MEDICAL_HISTORY",
  "PERSONAL_HISTORY",
  "MARITAL_OBSTETRIC_HISTORY",
  "FAMILY_HISTORY",
  "PHYSICAL_EXAMINATION",
  "AUXILIARY_EXAMINATION",
  "PRELIMINARY_DIAGNOSIS",
  "TREATMENT_PLAN",
  "COURSE_INFO",
  "DISCHARGE_INFO",
];

export type CourseGroup = {
  key: string;
  label: string;
  sourceLabel: string;
  /** 组内唯一日期；多条日期不同则为空，日期留在每条上显示。 */
  date: string;
  items: MedcaseClinicalItem[];
};

export function groupCourseItems(items: MedcaseClinicalItem[]): CourseGroup[] {
  const groups = new Map<string, CourseGroup>();
  items.forEach((item) => {
    const label = item.type_label || item.fields.name || "其他";
    const key = `${item.data_source || ""}:${item.data_type || label}`;
    const group = groups.get(key) ?? {
      key, label, sourceLabel: item.source_label || "", date: item.visit_date || "", items: [],
    };
    group.items.push(item);
    if (group.date !== (item.visit_date || "")) group.date = "";
    groups.set(key, group);
  });
  const rank = (group: CourseGroup) => {
    const index = COURSE_TYPE_ORDER.indexOf(group.items[0].data_type || "");
    return index === -1 ? COURSE_TYPE_ORDER.length : index;
  };
  return [...groups.values()].sort((left, right) => rank(left) - rank(right));
}

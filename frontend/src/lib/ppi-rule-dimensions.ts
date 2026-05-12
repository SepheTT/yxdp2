export const PPI_RULE_DIMENSIONS = [
  "indication",
  "drug_selection",
  "duplicate_medication",
  "dose_route_frequency",
  "ddi",
] as const;

export type PpiRuleDimension = (typeof PPI_RULE_DIMENSIONS)[number];

export const PPI_RULE_DIMENSION_LABELS_ZH: Record<PpiRuleDimension, string> = {
  indication: "适应证评估",
  drug_selection: "药物选择",
  duplicate_medication: "重复用药",
  dose_route_frequency: "用法用量",
  ddi: "相互作用 DDI",
};

export const PPI_RULE_OPERATOR_LABELS_ZH: Record<string, string> = {
  has_drug_class: "存在指定药物类别",
  count_drug_class_at_least: "同类药物数量达到阈值",
  has_drug_pair: "存在指定药物组合",
  missing_indication_tag: "缺少适应证标签",
  dose_outside_range: "剂量超出范围或缺失",
  route_not_allowed: "给药途径不在允许列表",
  frequency_not_allowed: "给药频次不在允许列表",
  special_population_flag: "特殊人群/器官功能标记",
  ddi_pair_in_catalog: "命中 DDI 字典",
};

const DIMENSION_ORDER = new Map<string, number>(
  PPI_RULE_DIMENSIONS.map((dimension, index) => [dimension, index]),
);

export function ppiRuleDimensionLabel(value: unknown): string {
  const key = String(value || "").trim();
  if (!key) return "未分组";
  return PPI_RULE_DIMENSION_LABELS_ZH[key as PpiRuleDimension] || key;
}

export function ppiRuleOperatorLabel(value: unknown): string {
  const key = String(value || "").trim();
  if (!key) return "未知条件";
  return PPI_RULE_OPERATOR_LABELS_ZH[key] || key;
}

export function comparePpiRuleDimensions(left: string, right: string): number {
  const leftOrder = DIMENSION_ORDER.get(left);
  const rightOrder = DIMENSION_ORDER.get(right);
  if (leftOrder != null && rightOrder != null) return leftOrder - rightOrder;
  if (leftOrder != null) return -1;
  if (rightOrder != null) return 1;
  return ppiRuleDimensionLabel(left).localeCompare(ppiRuleDimensionLabel(right), "zh-CN");
}

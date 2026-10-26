import type { TableInspection, TableMapping } from './table-review-types';

export const calculationFields: Record<string, string> = { specification:'规格', quantity:'数量', dose:'每次剂量', frequency:'频次', route:'途径', packaging:'包装单位', raw_name:'名称', dosage_form:'剂型' };

export function matchCalculationColumns(inspection: TableInspection): TableMapping {
  const mapping = inspection.mapping;
  const fields = Object.entries(inspection.fields).filter(([field]) => mapping.column_mapping[field]);
  const calc = { ...mapping.supply_days_mapping };
  for (const [key, label] of Object.entries(calculationFields)) {
    if (calc[key]) continue;
    const exact = fields.filter(([, title]) => title === label);
    const candidates = exact.length ? exact : fields.filter(([, title]) => title.includes(label));
    if (candidates.length === 1) calc[key] = candidates[0][0];
  }
  return { ...mapping, supply_days_mapping: calc };
}

/** The host's grouping hint, until the user has chosen a grouping of their own. */
export function groupingSuggestion(inspection: TableInspection, mapping: TableMapping) {
  const hint = inspection.group_suggestion;
  if (!hint || mapping.group_key_field) return null;
  const field = Object.keys(inspection.fields).find(key => mapping.column_mapping[key] === hint.column);
  const label = inspection.columns.find(column => column.column === hint.column)?.label;
  const count = hint.rows.filter(row => row >= mapping.data_start_row).length;
  return field && label && count > 1 ? { field, label, value: hint.value, count, continuation: hint.continuation } : null;
}

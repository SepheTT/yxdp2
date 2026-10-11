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

export function groupingSuggestion(inspection: TableInspection, mapping: TableMapping) {
  for (const column of inspection.columns) {
    if (!/(号|编号|ID|id)$/.test(column.label)) continue;
    const field = Object.keys(inspection.fields).find(key => mapping.column_mapping[key] === column.column);
    if (!field) continue;
    for (const duplicate of inspection.duplicate_values?.[column.column] || []) {
      const count = duplicate.rows.filter(row => row >= mapping.data_start_row).length;
      if (count > 1) return { field, label: column.label, value: duplicate.value, count };
    }
  }
  return null;
}

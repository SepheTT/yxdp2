import type {TableMapping, TableToolBinding, TableToolInput} from './table-review-types';

export function bindingColumn(binding: TableToolBinding | undefined): string {
  return typeof binding === 'string' ? binding : binding?.extract_from || '';
}

export function bindingOption(binding: TableToolBinding | undefined): string {
  return typeof binding === 'string' ? binding : binding ? JSON.stringify(['extract_from', binding.extract_from]) : '';
}

export function toolBindingsValid(mapping: TableMapping, definitions: TableToolInput[]): boolean {
  const columns = new Set<string>();
  const valid = Object.entries(mapping.tool_inputs || {}).every(([tool, inputs]) => {
    const definition = definitions.find(d => d.tool === tool);
    return definition && Object.entries(inputs).every(([key, binding]) => {
      if (typeof binding !== 'string') columns.add(binding.extract_from);
      return definition.inputs.some(i => i.key === key) && !!mapping.column_mapping[bindingColumn(binding)];
    });
  });
  return valid && columns.size <= 1 && definitions.every(d => d.inputs.every(i =>
    !i.required || !!mapping.column_mapping[bindingColumn(mapping.tool_inputs?.[d.tool]?.[i.key])]));
}

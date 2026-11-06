import { ApiRequestError } from '@/lib/api';

export function tablePreparationError(error: unknown): string {
  const code = error instanceof ApiRequestError ? error.error_code || error.detail : '';
  const messages: Record<string, string> = {
    empty_data_rows: '当前工作表没有数据行。请补充数据，或核对数据起始行后重新预览。',
    empty_table: '当前工作表是空的。请补充表头和数据，或选择有内容的工作表。',
    unsupported_table_format: '这个入口只支持 XLSX / CSV，请另存为这两种格式后重新上传。',
    sheet_not_found: '找不到选定的工作表，请重新选择工作表。',
    invalid_header_or_data_rows: '表头行或数据起始行不正确。数据起始行必须在表头之后。',
    mapping_or_data_out_of_bounds: '列对应超出了工作表范围，请重新选择列并核对数据起始行。',
    required_columns_missing: '缺少必填的列对应，请补全本能力声明的输入列后重新预览。',
    mapping_column_conflict: '多个字段对应了同一列，请核对列对应。',
    table_bounds_exceeded: '表格过大，请拆分为较小的文件后上传。',
    formula_cell_requires_verified_value: '表格中有公式单元格，请先复制并粘贴为已核对的值，再上传。',
    tool_inputs_required: '平台能力的必填输入尚未选择对应列，请补全后重新预览。',
    tool_inputs_invalid: '平台能力的输入列对应无效，请重新选择。',
    TABLE_MAPPING_INVALID: '无法按当前设置读取表格，请核对工作表、表头行、数据起始行和列对应后重新预览。',
  };
  if (code && messages[code]) return messages[code];
  if (error instanceof ApiRequestError) {
    if (error.status === 403) return '没有权限读取这个文件或运行这个能力，请改选可访问的文件和版本。';
    if (error.status === 404) return '文件或能力版本已不存在，请重新选择。';
    if (error.status === 409) return '文件或能力版本状态已变化，请重新读取并预览。';
  }
  return '暂时无法读取表格，请稍后重试。';
}

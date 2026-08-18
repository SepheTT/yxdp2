export const TABLE_INHERIT_MARKER = "^";
export const TABLE_MIN_ROWS = 2;
export const TABLE_MAX_ROWS = 200;
export const TABLE_MIN_COLUMNS = 2;
export const TABLE_MAX_COLUMNS = 20;
export const TABLE_MAX_CELL_CHARS = 4_000;
export const TABLE_MAX_PAYLOAD_BYTES = 256 * 1024;

export type TableCellPosition = {
  row: number;
  column: number;
};

export type TableCellRange = {
  start: TableCellPosition;
  end: TableCellPosition;
};

export type TableMatrixValidation = {
  error: string | null;
  position?: TableCellPosition;
};

export type TableProjectedCell = TableCellPosition & {
  value: string;
  rowSpan: number;
};

export type TableCellUpdate = {
  matrix: string[][];
  error: string | null;
};

export function createEmptyTableMatrix(rows = TABLE_MIN_ROWS, columns = TABLE_MIN_COLUMNS): string[][] {
  const safeRows = Math.min(TABLE_MAX_ROWS, Math.max(TABLE_MIN_ROWS, rows));
  const safeColumns = Math.min(TABLE_MAX_COLUMNS, Math.max(TABLE_MIN_COLUMNS, columns));
  return Array.from({ length: safeRows }, () => Array.from({ length: safeColumns }, () => ""));
}

export function cloneTableMatrix(matrix: string[][]): string[][] {
  return matrix.map((row) => [...row]);
}

export function normalizeRepairText(value: string): string {
  return value.replace(/\r\n?/g, "\n").replace(/[ \t]+\n/g, "\n").trim();
}

export function normalizeRepairList(value: string): string[] {
  return value
    .replace(/\r\n?/g, "\n")
    .split("\n")
    .map((item) => normalizeRepairText(item))
    .filter(Boolean);
}

export function normalizeRepairMatrix(matrix: string[][]): string[][] {
  return matrix.map((row) => row.map((cell) => normalizeRepairText(cell)));
}

export function tableRepairPayloadByteLength(caption: string, matrix: string[][], footnote: string): number {
  const normalized = {
    caption: normalizeRepairList(caption),
    matrix: normalizeRepairMatrix(matrix),
    footnote: normalizeRepairList(footnote),
  };
  const array = (items: string[]) => `[${items.map((item) => JSON.stringify(item)).join(", ")}]`;
  const matrixJson = `[${normalized.matrix.map((row) => array(row)).join(", ")}]`;
  const pythonStyleJson = `{"caption": ${array(normalized.caption)}, "matrix": ${matrixJson}, "footnote": ${array(normalized.footnote)}}`;
  return new TextEncoder().encode(pythonStyleJson).byteLength;
}

export function validateTableMatrix(matrix: string[][]): TableMatrixValidation {
  const rowCount = matrix.length;
  const columnCount = matrix[0]?.length ?? 0;
  if (rowCount < TABLE_MIN_ROWS || rowCount > TABLE_MAX_ROWS) {
    return { error: `表格需为 ${TABLE_MIN_ROWS}–${TABLE_MAX_ROWS} 行。` };
  }
  if (columnCount < TABLE_MIN_COLUMNS || columnCount > TABLE_MAX_COLUMNS) {
    return { error: `表格需为 ${TABLE_MIN_COLUMNS}–${TABLE_MAX_COLUMNS} 列。` };
  }
  if (matrix.some((row) => row.length !== columnCount)) {
    return { error: "每一行的列数必须一致。" };
  }
  for (let row = 0; row < rowCount; row += 1) {
    for (let column = 0; column < columnCount; column += 1) {
      const value = normalizeRepairText(matrix[row][column]);
      if (value.length > TABLE_MAX_CELL_CHARS) {
        return { error: "单个单元格不能超过 4,000 字。", position: { row, column } };
      }
      if (row === 0 && (!value || value === TABLE_INHERIT_MARKER)) {
        return { error: "表头不能为空，也不能使用继承标记。", position: { row, column } };
      }
      if (value !== TABLE_INHERIT_MARKER) continue;
      let origin = row - 1;
      while (origin >= 0 && normalizeRepairText(matrix[origin][column]) === TABLE_INHERIT_MARKER) origin -= 1;
      if (origin < 0 || !normalizeRepairText(matrix[origin][column])) {
        return { error: "纵向合并缺少有效的起始单元格。", position: { row, column } };
      }
    }
  }
  return { error: null };
}

export function tableMergeOrigin(matrix: string[][], position: TableCellPosition): TableCellPosition {
  let row = position.row;
  while (row > 0 && matrix[row]?.[position.column] === TABLE_INHERIT_MARKER) row -= 1;
  return { row, column: position.column };
}

export function tableMergeEndRow(matrix: string[][], position: TableCellPosition): number {
  const origin = tableMergeOrigin(matrix, position);
  let end = origin.row;
  while (end + 1 < matrix.length && matrix[end + 1]?.[origin.column] === TABLE_INHERIT_MARKER) end += 1;
  return end;
}

export function tableCellRowSpan(matrix: string[][], position: TableCellPosition): number {
  if (matrix[position.row]?.[position.column] === TABLE_INHERIT_MARKER) return 0;
  return tableMergeEndRow(matrix, position) - position.row + 1;
}

export function projectTableMatrix(matrix: string[][]): TableProjectedCell[][] {
  return matrix.map((row, rowIndex) => row.flatMap((value, columnIndex) => {
    if (value === TABLE_INHERIT_MARKER) return [];
    return [{ row: rowIndex, column: columnIndex, value, rowSpan: tableCellRowSpan(matrix, { row: rowIndex, column: columnIndex }) }];
  }));
}

export function updateTableCell(matrix: string[][], position: TableCellPosition, nextValue: string): TableCellUpdate {
  const normalized = normalizeRepairText(nextValue);
  if (normalized === TABLE_INHERIT_MARKER) {
    return { matrix, error: "^ 是纵向合并的内部标记，不能作为单元格文字。" };
  }
  if (normalized.length > TABLE_MAX_CELL_CHARS) {
    return { matrix, error: "单个单元格不能超过 4,000 字。" };
  }
  if (!normalized && tableCellRowSpan(matrix, position) > 1) {
    return { matrix, error: "请先取消纵向合并，再清空起始单元格。" };
  }
  const next = cloneTableMatrix(matrix);
  next[position.row][position.column] = nextValue;
  return { matrix: next, error: null };
}

export function normalizeVerticalRange(range: TableCellRange | null): TableCellRange | null {
  if (!range || range.start.column !== range.end.column) return null;
  return {
    start: { row: Math.min(range.start.row, range.end.row), column: range.start.column },
    end: { row: Math.max(range.start.row, range.end.row), column: range.start.column },
  };
}

export function verticalMergeError(matrix: string[][], range: TableCellRange | null): string | null {
  const normalized = normalizeVerticalRange(range);
  if (!normalized || normalized.start.row === normalized.end.row) return "请在同一列选择至少两个连续单元格。";
  if (normalized.start.row === 0) return "表头不能参与纵向合并。";
  const column = normalized.start.column;
  const originValue = normalizeRepairText(matrix[normalized.start.row]?.[column] ?? "");
  if (!originValue || originValue === TABLE_INHERIT_MARKER) return "合并范围的第一个单元格必须有文字。";
  for (let row = normalized.start.row + 1; row <= normalized.end.row; row += 1) {
    const value = normalizeRepairText(matrix[row]?.[column] ?? "");
    if (value && value !== TABLE_INHERIT_MARKER) return "请先清空后续单元格，避免合并时丢失内容。";
  }
  return null;
}

export function mergeTableCellsVertically(matrix: string[][], range: TableCellRange): TableCellUpdate {
  const normalized = normalizeVerticalRange(range);
  const error = verticalMergeError(matrix, normalized);
  if (!normalized || error) return { matrix, error };
  const next = cloneTableMatrix(matrix);
  for (let row = normalized.start.row + 1; row <= normalized.end.row; row += 1) {
    next[row][normalized.start.column] = TABLE_INHERIT_MARKER;
  }
  return { matrix: next, error: null };
}

export function unmergeTableCellsVertically(matrix: string[][], position: TableCellPosition): TableCellUpdate {
  const origin = tableMergeOrigin(matrix, position);
  const end = tableMergeEndRow(matrix, origin);
  if (end === origin.row) return { matrix, error: "当前单元格没有纵向合并。" };
  const next = cloneTableMatrix(matrix);
  for (let row = origin.row + 1; row <= end; row += 1) next[row][origin.column] = "";
  return { matrix: next, error: null };
}

export function insertTableRow(matrix: string[][], index: number): string[][] {
  if (matrix.length >= TABLE_MAX_ROWS) return matrix;
  const safeIndex = Math.max(0, Math.min(matrix.length, index));
  const columns = matrix[0]?.length ?? TABLE_MIN_COLUMNS;
  const inserted = Array.from({ length: columns }, (_, column) => (
    safeIndex > 0 && safeIndex < matrix.length && matrix[safeIndex]?.[column] === TABLE_INHERIT_MARKER
      ? TABLE_INHERIT_MARKER
      : ""
  ));
  const next = cloneTableMatrix(matrix);
  next.splice(safeIndex, 0, inserted);
  return next;
}

export function deleteTableRow(matrix: string[][], index: number): string[][] {
  if (matrix.length <= TABLE_MIN_ROWS || index < 0 || index >= matrix.length) return matrix;
  const deleted = [...matrix[index]];
  const next = cloneTableMatrix(matrix);
  next.splice(index, 1);
  if (index < next.length) {
    for (let column = 0; column < deleted.length; column += 1) {
      if (deleted[column] !== TABLE_INHERIT_MARKER && next[index]?.[column] === TABLE_INHERIT_MARKER) {
        next[index][column] = deleted[column];
      }
    }
  }
  return next;
}

export function insertTableColumn(matrix: string[][], index: number): string[][] {
  const columns = matrix[0]?.length ?? 0;
  if (columns >= TABLE_MAX_COLUMNS) return matrix;
  const safeIndex = Math.max(0, Math.min(columns, index));
  return matrix.map((row) => {
    const next = [...row];
    next.splice(safeIndex, 0, "");
    return next;
  });
}

export function deleteTableColumn(matrix: string[][], index: number): string[][] {
  const columns = matrix[0]?.length ?? 0;
  if (columns <= TABLE_MIN_COLUMNS || index < 0 || index >= columns) return matrix;
  return matrix.map((row) => row.filter((_, column) => column !== index));
}

"use client";

import { useEffect, useMemo, useRef, useState } from "react";
import { ChevronDown } from "lucide-react";

import { Button } from "@/components/ui/button";
import {
  DropdownMenu,
  DropdownMenuContent,
  DropdownMenuItem,
  DropdownMenuTrigger,
} from "@/components/ui/dropdown-menu";
import { cn } from "@/lib/utils";

import {
  TABLE_MAX_COLUMNS,
  TABLE_MAX_ROWS,
  TABLE_MIN_COLUMNS,
  TABLE_MIN_ROWS,
  deleteTableColumn,
  deleteTableRow,
  insertTableColumn,
  insertTableRow,
  mergeTableCellsVertically,
  normalizeVerticalRange,
  projectTableMatrix,
  tableCellRowSpan,
  type TableCellPosition,
  type TableCellRange,
  unmergeTableCellsVertically,
  updateTableCell,
  verticalMergeError,
} from "./document-table-matrix-editor";

export type MatrixCellError = {
  row: number;
  column: number;
  message: string;
};

type Props = {
  matrix: string[][];
  onChange: (matrix: string[][]) => void;
  cellError?: MatrixCellError | null;
};

function samePosition(left: TableCellPosition | null, right: TableCellPosition): boolean {
  return Boolean(left && left.row === right.row && left.column === right.column);
}

function positionInRange(position: TableCellPosition, range: TableCellRange | null): boolean {
  const normalized = normalizeVerticalRange(range);
  return Boolean(
    normalized
      && position.column === normalized.start.column
      && position.row >= normalized.start.row
      && position.row <= normalized.end.row,
  );
}

export function DocumentTableMatrixEditor({ matrix, onChange, cellError }: Props) {
  const [active, setActive] = useState<TableCellPosition>({ row: 0, column: 0 });
  const [range, setRange] = useState<TableCellRange | null>(null);
  const [localError, setLocalError] = useState<string | null>(null);
  const refs = useRef(new Map<string, HTMLTextAreaElement>());
  const projected = useMemo(() => projectTableMatrix(matrix), [matrix]);
  const columnCount = matrix[0]?.length ?? 0;
  const selectedSpan = tableCellRowSpan(matrix, active);
  const mergeError = verticalMergeError(matrix, range);

  useEffect(() => {
    if (!cellError) return;
    const position = { row: cellError.row - 1, column: cellError.column - 1 };
    setActive(position);
    setRange(null);
    refs.current.get(`${position.row}:${position.column}`)?.focus();
  }, [cellError]);

  const commit = (next: string[][], nextActive = active) => {
    if (next === matrix) return;
    onChange(next);
    setActive(nextActive);
    setRange(null);
    setLocalError(null);
  };

  const select = (position: TableCellPosition, shiftKey: boolean) => {
    if (shiftKey && active.column === position.column && active.row > 0 && position.row > 0) {
      setRange({ start: active, end: position });
      setLocalError(null);
      return;
    }
    setActive(position);
    setRange(null);
    setLocalError(null);
  };

  const update = (position: TableCellPosition, value: string) => {
    const result = updateTableCell(matrix, position, value);
    if (result.error) {
      setLocalError(result.error);
      return;
    }
    onChange(result.matrix);
    setLocalError(null);
  };

  const merge = () => {
    if (!range) return;
    const result = mergeTableCellsVertically(matrix, range);
    if (result.error) {
      setLocalError(result.error);
      return;
    }
    const normalized = normalizeVerticalRange(range);
    commit(result.matrix, normalized?.start ?? active);
  };

  const unmerge = () => {
    const result = unmergeTableCellsVertically(matrix, active);
    if (result.error) {
      setLocalError(result.error);
      return;
    }
    commit(result.matrix);
  };

  const cellErrorPosition = cellError
    ? { row: cellError.row - 1, column: cellError.column - 1 }
    : null;

  return (
    <div className="space-y-3" data-testid="document-table-matrix-editor">
      <div className="flex flex-wrap items-center gap-2">
        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="outline" size="sm" disabled={matrix.length >= TABLE_MAX_ROWS}>
              新增行<ChevronDown className="ml-1 h-3.5 w-3.5" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start">
            <DropdownMenuItem onSelect={() => commit(insertTableRow(matrix, active.row), { row: active.row, column: active.column })}>在上方插入行</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => commit(insertTableRow(matrix, active.row + 1), { row: active.row + 1, column: active.column })}>在下方插入行</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>

        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="outline" size="sm" disabled={columnCount >= TABLE_MAX_COLUMNS}>
              新增列<ChevronDown className="ml-1 h-3.5 w-3.5" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start">
            <DropdownMenuItem onSelect={() => commit(insertTableColumn(matrix, active.column), { row: active.row, column: active.column })}>在左侧插入列</DropdownMenuItem>
            <DropdownMenuItem onSelect={() => commit(insertTableColumn(matrix, active.column + 1), { row: active.row, column: active.column + 1 })}>在右侧插入列</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>

        <DropdownMenu>
          <DropdownMenuTrigger asChild>
            <Button variant="outline" size="sm">
              删除<ChevronDown className="ml-1 h-3.5 w-3.5" />
            </Button>
          </DropdownMenuTrigger>
          <DropdownMenuContent align="start">
            <DropdownMenuItem disabled={matrix.length <= TABLE_MIN_ROWS} onSelect={() => commit(deleteTableRow(matrix, active.row), { row: Math.min(active.row, matrix.length - 2), column: active.column })}>删除所选行</DropdownMenuItem>
            <DropdownMenuItem disabled={columnCount <= TABLE_MIN_COLUMNS} onSelect={() => commit(deleteTableColumn(matrix, active.column), { row: active.row, column: Math.min(active.column, columnCount - 2) })}>删除所选列</DropdownMenuItem>
          </DropdownMenuContent>
        </DropdownMenu>

        <Button variant="outline" size="sm" disabled={!range || Boolean(mergeError)} onClick={merge}>纵向合并</Button>
        <Button variant="outline" size="sm" disabled={selectedSpan <= 1} onClick={unmerge}>取消纵向合并</Button>
        <span className="ml-auto text-xs text-muted-foreground">普通点击选择；Shift 点击同列终点</span>
      </div>

      <div className="max-h-[48vh] overflow-auto rounded-lg border border-border bg-card">
        <table className="w-full min-w-[620px] border-collapse text-sm">
          <tbody>
            {projected.map((row, rowIndex) => (
              <tr key={rowIndex}>
                <th className="sticky left-0 z-10 w-10 border border-faint bg-surface-raised px-2 py-2 text-center text-xs font-medium text-muted-foreground">{rowIndex + 1}</th>
                {row.map((cell) => {
                  const position = { row: cell.row, column: cell.column };
                  const selected = samePosition(active, position) || positionInRange(position, range);
                  const invalid = samePosition(cellErrorPosition, position);
                  return (
                    <td
                      key={`${cell.row}:${cell.column}`}
                      rowSpan={cell.rowSpan}
                      className={cn(
                        "min-w-[220px] border border-faint p-0 align-top",
                        cell.row === 0 && "bg-surface-raised",
                        selected && "relative z-[1] ring-2 ring-inset ring-primary",
                        invalid && "bg-danger-bg ring-2 ring-inset ring-danger",
                      )}
                    >
                      <textarea
                        ref={(node) => {
                          const key = `${cell.row}:${cell.column}`;
                          if (node) refs.current.set(key, node);
                          else refs.current.delete(key);
                        }}
                        value={cell.value}
                        rows={cell.rowSpan > 1 ? Math.min(8, Math.max(3, cell.rowSpan)) : cell.row === 0 ? 1 : 2}
                        maxLength={4_000}
                        aria-label={`第 ${cell.row + 1} 行第 ${cell.column + 1} 列`}
                        aria-invalid={invalid || undefined}
                        data-testid={`matrix-cell-${cell.row + 1}-${cell.column + 1}`}
                        className={cn(
                          "block w-full resize-y bg-transparent px-3 py-2 leading-relaxed outline-none",
                          cell.row === 0 && "min-h-10 font-semibold",
                          cell.rowSpan > 1 && "h-full min-h-28",
                        )}
                        onMouseDown={(event) => select(position, event.shiftKey)}
                        onFocus={() => {
                          if (!samePosition(active, position) && !range) setActive(position);
                        }}
                        onChange={(event) => update(position, event.target.value)}
                      />
                      {invalid ? <p className="px-3 pb-2 text-xs text-danger-fg">{cellError?.message}</p> : null}
                    </td>
                  );
                })}
              </tr>
            ))}
          </tbody>
        </table>
      </div>

      <div className="flex flex-wrap items-center justify-between gap-2 text-xs">
        <span className="text-muted-foreground">{matrix.length} 行 × {columnCount} 列</span>
        {localError ? <span className="text-danger-fg" role="alert">{localError}</span> : range && mergeError ? <span className="text-muted-foreground">{mergeError}</span> : null}
      </div>
    </div>
  );
}

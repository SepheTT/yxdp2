"use client";

import React from "react";
import { useEffect, useMemo, useState } from "react";
import { ExternalLink, Table2 } from "lucide-react";

import type { DocumentTablePreview } from "@/lib/api";
import { Badge } from "@/components/ui/badge";
import { Button } from "@/components/ui/button";
import { documentDistillationTableStructureLabel } from "@/lib/document-distillation-workbench";

export function DocumentTableViewer({
  table,
  highlightedCellIds,
  highlightedRowIds,
  onOpenPdf,
}: {
  table: DocumentTablePreview;
  highlightedCellIds?: Set<string>;
  highlightedRowIds?: Set<string>;
  onOpenPdf?: (page: number) => void;
}) {
  const rows = useMemo(() => {
    const grouped = new Map<number, typeof table.cells>();
    for (const cell of table.cells) {
      grouped.set(cell.row_index, [...(grouped.get(cell.row_index) || []), cell]);
    }
    return [...grouped.entries()]
      .sort(([left], [right]) => left - right)
      .map(([rowIndex, cells]) => ({
        rowIndex,
        cells: [...cells].sort((left, right) => left.column_index - right.column_index),
      }));
  }, [table.cells]);
  const shouldCollapse = rows.length > 200 || table.cells.length > 2000;
  const [showFullTable, setShowFullTable] = useState(!shouldCollapse);

  useEffect(() => {
    setShowFullTable(!shouldCollapse);
  }, [shouldCollapse, table.table_id]);

  const firstPage = table.page_numbers[0] || table.page_no || 1;

  return (
    <section className="border-t" data-testid="document-table-viewer">
      <div className="flex flex-wrap items-start justify-between gap-3 px-4 py-3">
        <div className="min-w-0">
          <div className="flex flex-wrap items-center gap-2">
            <Table2 className="size-4 text-muted-foreground" />
            <h3 className="text-sm font-semibold">{table.caption.join(" ") || `表格 ${table.table_id}`}</h3>
            <Badge variant={table.structure_status === "structured" ? "success" : "warning"}>
              {documentDistillationTableStructureLabel(table.structure_status)}
            </Badge>
          </div>
          <p className="mt-1 text-xs text-muted-foreground">
            {rows.length} 行 · {table.cells.length} 个单元格 · 第 {table.page_numbers.join(", ") || table.page_no || "-"} 页
          </p>
        </div>
        {onOpenPdf ? (
          <Button type="button" size="sm" variant="outline" onClick={() => onOpenPdf(firstPage)}>
            <ExternalLink className="size-4" />查看 PDF 原页
          </Button>
        ) : null}
      </div>

      {shouldCollapse && !showFullTable ? (
        <div className="border-t px-4 py-8 text-center">
          <p className="text-sm text-muted-foreground">该表较大，展开后将完整渲染全部行和合并单元格。</p>
          <Button className="mt-3" type="button" variant="outline" onClick={() => setShowFullTable(true)}>
            显示完整表格
          </Button>
        </div>
      ) : (
        <div className="max-h-[620px] overflow-auto border-t">
          <table className="min-w-full border-collapse text-sm">
            <tbody>
              {rows.map(({ rowIndex, cells }) => (
                <tr key={rowIndex}>
                  {cells.map((cell) => {
                    const Cell = cell.is_header ? "th" : "td";
                    const highlighted = highlightedCellIds?.has(cell.cell_id)
                      || highlightedRowIds?.has(cell.row_id);
                    return (
                      <Cell
                        key={cell.cell_id}
                        rowSpan={cell.rowspan}
                        colSpan={cell.colspan}
                        className={`border px-3 py-2 text-left align-top ${
                          highlighted ? "bg-warning-bg ring-1 ring-inset ring-warning-border" : ""
                        }`}
                      >
                        {cell.text || cell.header_path.join(" / ") || "-"}
                      </Cell>
                    );
                  })}
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}

      {table.footnote.length ? (
        <div className="border-t px-4 py-3 text-xs leading-5 text-muted-foreground">
          {table.footnote.join(" ")}
        </div>
      ) : null}
    </section>
  );
}

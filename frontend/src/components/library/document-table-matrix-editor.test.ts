import assert from "node:assert/strict";

import {
  TABLE_INHERIT_MARKER,
  createEmptyTableMatrix,
  deleteTableColumn,
  deleteTableRow,
  insertTableColumn,
  insertTableRow,
  mergeTableCellsVertically,
  projectTableMatrix,
  tableRepairPayloadByteLength,
  unmergeTableCellsVertically,
  updateTableCell,
  validateTableMatrix,
  verticalMergeError,
} from "./document-table-matrix-editor";

const empty = createEmptyTableMatrix();
assert.deepEqual(empty, [["", ""], ["", ""]]);
assert.equal(validateTableMatrix(empty).position?.row, 0);

const base = [
  ["危险因素", "预防建议"],
  ["呼吸衰竭", "使用 PPIs"],
  ["凝血功能障碍", ""],
  ["严重创伤", ""],
];

const merged = mergeTableCellsVertically(base, {
  start: { row: 1, column: 1 },
  end: { row: 3, column: 1 },
});
assert.equal(merged.error, null);
assert.deepEqual(merged.matrix.map((row) => row[1]), ["预防建议", "使用 PPIs", "^", "^"]);
assert.equal(projectTableMatrix(merged.matrix)[1][1].rowSpan, 3);
assert.equal(projectTableMatrix(merged.matrix)[2].length, 1);

assert.match(
  verticalMergeError([
    ["危险因素", "预防建议"],
    ["呼吸衰竭", "建议一"],
    ["凝血功能障碍", "不能丢失"],
  ], { start: { row: 1, column: 1 }, end: { row: 2, column: 1 } }) || "",
  /避免合并时丢失内容/,
);

const insertedInside = insertTableRow(merged.matrix, 2);
assert.equal(insertedInside[2][1], TABLE_INHERIT_MARKER);
assert.equal(projectTableMatrix(insertedInside)[1][1].rowSpan, 4);

const deletedInherited = deleteTableRow(insertedInside, 2);
assert.deepEqual(deletedInherited, merged.matrix);

const deletedOrigin = deleteTableRow(merged.matrix, 1);
assert.equal(deletedOrigin[1][1], "使用 PPIs");
assert.equal(deletedOrigin[2][1], TABLE_INHERIT_MARKER);
assert.equal(projectTableMatrix(deletedOrigin)[1][1].rowSpan, 2);

const unmerged = unmergeTableCellsVertically(merged.matrix, { row: 1, column: 1 });
assert.equal(unmerged.error, null);
assert.deepEqual(unmerged.matrix.map((row) => row[1]), ["预防建议", "使用 PPIs", "", ""]);

assert.match(updateTableCell(merged.matrix, { row: 1, column: 1 }, "").error || "", /先取消纵向合并/);
assert.match(updateTableCell(base, { row: 2, column: 1 }, " ^ ").error || "", /内部标记/);
assert.match(updateTableCell(base, { row: 2, column: 1 }, "x".repeat(4_001)).error || "", /4,000/);

const withColumn = insertTableColumn(base, 1);
assert.equal(withColumn[0].length, 3);
assert.equal(withColumn[0][1], "");
assert.deepEqual(deleteTableColumn(withColumn, 1), base);

const cannotDeleteLastColumns = deleteTableColumn(base, 0);
assert.equal(cannotDeleteLastColumns, base);
const cannotDeleteLastRows = deleteTableRow([["a", "b"], ["c", "d"]], 1);
assert.equal(cannotDeleteLastRows.length, 2);

const table4 = [
  ["危险因素", "预防建议"],
  ...Array.from({ length: 12 }, (_, index) => [
    `高危因素${index + 1}`,
    index === 0 ? "具有1项高危情况者应使用PPIs预防应激性溃疡" : TABLE_INHERIT_MARKER,
  ]),
  ...Array.from({ length: 5 }, (_, index) => [
    `危险因素${index + 1}`,
    index === 0 ? "同时具有任意2项危险因素时也应考虑使用PPIs预防应激性溃疡" : TABLE_INHERIT_MARKER,
  ]),
];
assert.deepEqual([table4.length, table4[0].length], [18, 2]);
assert.equal(validateTableMatrix(table4).error, null);
const projectedTable4 = projectTableMatrix(table4);
assert.equal(projectedTable4[1][1].rowSpan, 12);
assert.equal(projectedTable4[13][1].rowSpan, 5);
assert.equal(projectedTable4.slice(2, 13).every((row) => row.length === 1), true);

const hugeMatrix = Array.from({ length: 200 }, () => Array.from({ length: 20 }, () => "x".repeat(100)));
assert.equal(tableRepairPayloadByteLength("", hugeMatrix, "") > 256 * 1024, true);

console.log("document table matrix editor tests passed");

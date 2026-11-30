/** 任务中心的展示口径：截止时间换算与状态文案（纯函数）。 */
import assert from "node:assert/strict";
import test from "node:test";

import {
  TASK_ASSIGNEE_STATUS_LABELS,
  TASK_REVIEW_STATUS_LABELS,
  TASK_STATUS_LABELS,
  TASK_STATUS_TABS,
  formatTaskDueDate,
  taskDueInputToISO,
} from "@/lib/hospital-api";

test("datetime-local 按东八区换算成带时区的 ISO", () => {
  assert.equal(taskDueInputToISO("2026-09-30T18:00"), "2026-09-30T10:00:00.000Z");
  assert.equal(taskDueInputToISO(""), null);
  assert.equal(taskDueInputToISO("不是时间"), null);
});

test("状态文案覆盖五个任务状态与四个执行人状态", () => {
  assert.deepEqual(Object.keys(TASK_STATUS_LABELS).sort(),
    ["cancelled", "completed", "in_progress", "pending", "submitted"]);
  assert.deepEqual(Object.keys(TASK_ASSIGNEE_STATUS_LABELS).sort(),
    ["completed", "in_progress", "pending", "submitted"]);
  assert.deepEqual(Object.keys(TASK_REVIEW_STATUS_LABELS).sort(),
    ["approved", "pending", "rejected"]);
  assert.equal(TASK_STATUS_LABELS.submitted, "待确认");
});

test("筛选页签不含已取消（我的任务没有这个状态）", () => {
  assert.equal(TASK_STATUS_TABS[0].value, null);
  assert.ok(TASK_STATUS_TABS.every((tab) => tab.value !== "cancelled"));
});

test("未设置截止时间时给出明确文案", () => {
  assert.equal(formatTaskDueDate(null), "未设置");
  assert.match(formatTaskDueDate("2026-09-30T10:00:00.000Z"), /2026/);
});

import assert from "node:assert/strict";
import { test } from "node:test";
import { groupOrdersByStartDate, orderCalendarTime, orderTimeText } from "./medication-order-groups";

test("orders use ascending source calendar dates and merge types within a day", () => {
  const rows = [
    { name: "late", order_type: "长期", start_time: "2026-01-03 18:30:12", stop_time: "2026-01-06" },
    { name: "unknown", order_type: "长期" },
    { name: "early", order_type: "临时", event_time_raw: "2026-01-03T08:00:00+08:00" },
    { name: "first", order_type: "长期", start_time: "2026-01-01" },
    { name: "invalid", order_type: "长期", start_time: "2026-02-30" },
  ];
  const groups = groupOrdersByStartDate(rows, (row) => row);
  assert.deepEqual(groups.map((group) => group.label), ["2026-01-01：用药医嘱", "2026-01-03：用药医嘱", "开始时间未明确：用药医嘱"]);
  assert.deepEqual(groups.map((group) => group.items.map((row) => row.name)), [["first"], ["early", "late"], ["unknown", "invalid"]]);
  assert.equal(orderTimeText(rows[0]), "2026-01-03 18:30:12 ~ 2026-01-06");
  assert.equal(orderTimeText(rows[2]), "2026-01-03T08:00:00+08:00");
  assert.equal(orderTimeText(rows[3]), "2026-01-01 ~");
  assert.equal(orderTimeText(rows[1]), "未提供 ~");
});

test("calendar validation retains date/time precision without timezone shifts", () => {
  for (const value of ["2024-02-29", "2026-01-02 03:04", "2026-01-02T03:04:05.120Z", "2026-01-02T23:30:00-08:00"]) {
    assert.equal(orderCalendarTime(value)?.date, value.slice(0, 10));
  }
  for (const value of ["2026-02-29", "0000-01-01", "2026-13-01", "2026-01-02 extra", "2026-01-02 03:60", "未知", ""]) {
    assert.equal(orderCalendarTime(value), null);
  }
});

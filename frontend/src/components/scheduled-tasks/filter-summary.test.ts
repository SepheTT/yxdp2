import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { scheduleLabel, scheduleTimezone } from "./presentation";

test("EX-015 history filter options are independent from the creation catalog", () => {
  const page = readFileSync("src/app/(reviewer)/scheduled-tasks/page.tsx", "utf8");
  assert.match(page, /canCreateTask\s*=\s*catalog\.status\s*===\s*"ready"\s*&&\s*availableCount\s*>\s*0/);
  assert.doesNotMatch(page, /可选能力\s*\{availableCount\}/);
  assert.match(page, /distinctSkills\.map/);
  assert.doesNotMatch(page, /可选能力\s*\{distinctSkills\.length\}/);
});

test("intervals preserve hours, minutes and residual seconds", () => {
  const interval = { trigger_type: "interval" as const, run_at: null, cron_expression: null };
  assert.equal(scheduleLabel({ ...interval, interval_seconds: 3600 }), "每 1 小时");
  assert.equal(scheduleLabel({ ...interval, interval_seconds: 5400 }), "每 1 小时 30 分钟");
  assert.equal(scheduleLabel({ ...interval, interval_seconds: 3661 }), "每 1 小时 1 分钟 1 秒");
  assert.equal(scheduleLabel({ ...interval, interval_seconds: 59 }), "每 59 秒");
  assert.equal(scheduleLabel({ ...interval, interval_seconds: null }), "—");
  assert.equal(scheduleTimezone("Asia/Shanghai"), "北京时间");
});

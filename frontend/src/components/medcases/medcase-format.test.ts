/**
 * 患者工作台状态徽标的口径：和病历管理的读入状态同一套说法，
 * 没有读入状态（非院内病案来源）时才退回「有没有可运行版本」。
 */
import assert from "node:assert/strict";
import test from "node:test";

import { medcaseReadStatusLabel, patientReadBadge } from "./medcase-format";

test("读入状态优先：待人工处理、使用旧版本时标黄并给出说明", () => {
  const badge = patientReadBadge({ status: "needs_manual", using_previous: true }, true);
  assert.equal(badge.label, "待人工处理");
  assert.equal(badge.ok, false);
  assert.equal(badge.usingPrevious, true);
});

test("已读入才算就绪", () => {
  assert.deepEqual(patientReadBadge({ status: "succeeded", using_previous: false }, false), {
    label: "已读入", ok: true, usingPrevious: false,
  });
  assert.equal(patientReadBadge({ status: "queued", using_previous: false }, true).label, "等待读入");
  assert.equal(patientReadBadge({ status: "unread", using_previous: false }, true).ok, false);
});

test("没有读入状态时退回病历就绪判断", () => {
  assert.deepEqual(patientReadBadge(null, true), { label: "病历已就绪", ok: true, usingPrevious: false });
  assert.deepEqual(patientReadBadge(undefined, false), { label: "病历待就绪", ok: false, usingPrevious: false });
});

test("未知状态不显示成已读入", () => {
  assert.equal(medcaseReadStatusLabel("something_new"), "尚未读入");
  assert.equal(medcaseReadStatusLabel(null), "尚未读入");
});

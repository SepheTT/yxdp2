import assert from "node:assert/strict";
import { test } from "node:test";
import { markdownExcerptText } from "./markdown-utils";
import { getRunResultStatus, type RunResultFacts } from "./run-result-status";
import { canViewTechnicalDetails } from "./technical-details-access";
import { formatVersionDate, formatVersionDisplay } from "./version-label";

const clear: RunResultFacts = { kind: "check", state: "complete", can_claim_clear: true };
const problem: RunResultFacts = { kind: "check", state: "incomplete", has_issues: true, needs_manual: true };

test("active run, published issue, unfinished, manual and clear have the specified priority", () => {
  assert.deepEqual(getRunResultStatus({ status: "running", result_status_facts: problem }), { label: "进行中", variant: "info" });
  assert.equal(getRunResultStatus({
    status: "success", result_status_facts: { ...problem, state: "processing" },
  })?.label, "进行中");
  assert.deepEqual(getRunResultStatus({ status: "partial_failed", result_status_facts: problem }), { label: "有问题", variant: "danger" });
  assert.deepEqual(getRunResultStatus({
    status: "success", result_status_facts: { ...problem, has_issues: false },
  }), { label: "未完成", variant: "warning" });
  assert.deepEqual(getRunResultStatus({
    status: "success", result_status_facts: { kind: "check", state: "coverage_unknown" },
  }), { label: "需人工核对", variant: "warning" });
  assert.deepEqual(getRunResultStatus({
    status: "success", result_status_facts: { ...clear, needs_manual: true },
  }), { label: "需人工核对", variant: "warning" });
  assert.deepEqual(getRunResultStatus({ status: "success", result_status_facts: clear }), { label: "未见问题", variant: "success" });
});

test("legacy success stays neutral and authored work uses its explicit manual-review facts", () => {
  assert.deepEqual(getRunResultStatus({ status: "success" }), {
    label: "已完成", variant: "secondary",
  });
  assert.equal(getRunResultStatus({
    status: "success", result_status_facts: { kind: "check", state: "complete" },
  })?.detailNote, "这次没有记录检查结论");
  for (const status of ["failed", "cancelled", "partial_failed", "blocked", "stopped", "interrupted"]) {
    assert.equal(getRunResultStatus({ status, result_status_facts: null })?.label, "未完成");
  }
  const writing: RunResultFacts = { kind: "other", state: "complete", needs_manual: true };
  assert.deepEqual(getRunResultStatus({ status: "success", result_status_facts: writing }), {
    label: "需人工核对", variant: "warning",
  });
  assert.equal(getRunResultStatus({ status: "queued", result_status_facts: writing })?.label, "进行中");
  assert.equal(getRunResultStatus({
    status: "success", result_status_facts: { ...writing, state: "incomplete" },
  })?.label, "未完成");
});

test("unavailable and unrecognized lifecycle states return no status even with stale result facts", () => {
  for (const status of [null, undefined, "", "unavailable", "loading", "unknown", "future_state"]) {
    assert.equal(getRunResultStatus({ status }), null);
    assert.equal(getRunResultStatus({ status, result_status_facts: problem }), null);
  }
});

test("the saved badge key is the status the server already used for filtering", () => {
  assert.deepEqual(getRunResultStatus({
    status:"success", result_status_facts:{kind:"check",state:"complete",can_claim_clear:true,status_key:"manual"},
  }), { label:"需人工核对", variant:"warning" });
});

test("only a known administrator can open authorized technical details", () => {
  for (const user of [null, undefined, { role: "member" }, { role: "viewer" }, { role: "administrator" }]) {
    assert.equal(canViewTechnicalDetails(user), false);
  }
  assert.equal(canViewTechnicalDetails({ role: "admin" }, true), false);
  assert.equal(canViewTechnicalDetails({ role: "admin" }, false, false), false);
  assert.equal(canViewTechnicalDetails({ role: "admin" }), true);
});

test("versions use the selected row's Shanghai creation date and never invent an ordinal", () => {
  assert.equal(formatVersionDate("2026-11-17T16:00:00Z"), "2026/11/18");
  assert.equal(formatVersionDate("2026-11-17 09:30:00"), "2026/11/17");
  assert.equal(formatVersionDate("2026-02-30"), null);
  assert.equal(formatVersionDate("2026-11-17Txx"), null);
  assert.equal(formatVersionDisplay({ versionNumber: 2, createdAt: "2026-11-17" }), "第 2 版（2026/11/17）");
  assert.equal(formatVersionDisplay({ versionNumber: 2, createdAt: "content-opaque" }), "第 2 版");
  assert.equal(formatVersionDisplay({ createdAt: "2026-11-17" }), null);
  assert.equal(formatVersionDisplay({ versionNumber: 1.5 }), null);
});

test("search excerpts parse Markdown and remove only supplied reference tokens outside code", () => {
  const markdown = [
    "## 执行摘要", "", "**1. 已查询**[S1][S2]，原样保留 1~3。",
    "", "| 项目 | 结果 |", "| --- | --- |", "| [说明](https://example.com) | `[S1]` |",
    "", "<script>danger()</script>",
  ].join("\n");
  assert.equal(markdownExcerptText(markdown, ["S1"]), "执行摘要 1. 已查询[S2]，原样保留 1~3。 项目 结果 说明 [S1]");
  assert.equal(markdownExcerptText("**结果说明：**文字"), "结果说明：文字");
  assert.equal(markdownExcerptText(String.raw`\*\*字面星号\*\*`), "**字面星号**");
});

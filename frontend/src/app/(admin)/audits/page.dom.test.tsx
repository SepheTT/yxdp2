import assert from "node:assert/strict";
import type { RunResultFacts } from "@/lib/run-result-status";
import { afterEach, test } from "node:test";
import React from "react";
import { mock, setRole } from "@/components/chat/entry-audit-test-support";

Object.defineProperty(globalThis, "self", { value: window, configurable: true });

const calls: Array<{ path: string; query?: Record<string, unknown> }> = [];
const syntheticFilename = "PRIVATE_SYNTHETIC_INPUT_NAME.pdf";
let currentStatus = "success";
let currentFacts: RunResultFacts | undefined;
let includeHistoricalSubjects = false;
let detailOutput = "合成运行输出";

mock("@/lib/auth-context", {
  useAuth: () => ({ user: { role: "admin" } }),
  useOptionalAuth: () => ({ user: { role: "admin" }, loading: false }),
});
mock("@/lib/api", {
  listGeneralTaskAudits: async (query: Record<string, unknown>) => {
    calls.push({ path: "current", query });
    return { total: 1, items: [{ run_id: "run-new", skill_name: "合成能力", status: currentStatus, result_status_facts: currentFacts, created_at: "2026-11-19T08:00:00Z",
      operator_display_name: "合成运行人", object_display_name: "病历原件" }] };
  },
  getGeneralTask: async (runId: string) => {
    calls.push({ path: runId });
    return { status: currentStatus, output: detailOutput, artifacts: [], created_at: "2026-11-19T08:00:00Z" };
  },
  listAuditSkills: async (kind: "general" | "review") => {
    calls.push({ path: `skills-${kind}` });
    return [{ skill_id: "demo-skill", skill_name: kind === "general" ? "合成能力" : "实际历史能力" }];
  },
  listAudits: async () => {
    calls.push({ path: "historical" });
    return {
      total: 2,
      items: [
        { run_id: "history-unknown", status: "legacy_unknown", finding_count: 2 },
        { run_id: "history-success", status: "success", finding_count: 3,
          ...(includeHistoricalSubjects ? { operator_display_name: "历史运行人", object_display_name: "病案号 MC04***" } : {}) },
      ],
    };
  },
  listDocumentAccessAudits: async () => ({
    total: 1,
    items: [{
      access_id: "access-demo", run_id: "run-old", user_id: "user-demo", user_display_name: "演示账号",
      access_type: "download", source_kind: "case", source_name: syntheticFilename, requested_page_no: 3,
    }],
  }),
});
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: React.PropsWithChildren) => <main>{children}</main> });
const Page = require("./page").default;
const { cleanup, render, fireEvent, waitFor, within } = require("@testing-library/react") as typeof import("@testing-library/react");
afterEach(() => { cleanup(); calls.length = 0; currentStatus = "success"; currentFacts = undefined; includeHistoricalSubjects = false; detailOutput = "合成运行输出"; setRole("admin"); });

test("uses the current production audit first and maps old execution URLs to result filters", async () => {
  window.history.replaceState({}, "", "/audits?skill_id=demo-skill&status=success&date_from=2026-11-01");
  const view = render(<Page />);
  const status = within(await view.findByRole("cell", { name:"已完成" })).getByText("已完成");
  assert.match(status.className, /bg-surface-subtle/);
  assert.doesNotMatch(status.className, /bg-success-bg/);
  assert.deepEqual(calls[0], {
    path: "current", query: { skill_id: "demo-skill", result_status: "completed", date_from: "2026-11-01", date_to: undefined, page: 1, page_size: 30 },
  });
  assert.equal(calls.some((call) => call.path === "historical"), false);
  await waitFor(() => assert.ok(calls.some((call) => call.path === "skills-general")));
  assert.equal(calls.some((call) => call.path === "skills-review"), false);
  const diagnostic = view.getByRole("link", { name: "查看运行诊断" }) as HTMLAnchorElement;
  const params = new URL(diagnostic.href).searchParams;
  assert.equal(params.get("run_id"), "run-new");
  assert.match(params.get("returnTo") || "", /date_from=2026-11-01/);
  fireEvent.click(view.getByRole("button", { name: "查看详情" }));
  assert.ok(await view.findByText("合成运行输出"));
  assert.equal(view.queryByText("这次没有记录检查结论"), null);
});

test("the audit request and filter display the same manual state as the row", async () => {
  currentFacts = {kind:"other",state:"complete",needs_manual:true,status_key:"manual"};
  window.history.replaceState({}, "", "/audits?result_status=manual");
  const view = render(<Page />);
  assert.ok(await view.findByRole("cell", {name:"需人工核对"}));
  assert.equal(view.getByRole("combobox", {name:"结果状态"}).textContent, "需人工核对");
  assert.equal(calls[0].query?.result_status, "manual");
  assert.equal(view.queryByText("执行成功"), null);
});

test("audit report names the original page and reserves raw paths for technical details", async () => {
  window.history.replaceState({}, "", "/audits");
  const path = "/api/v1/patient-records/versions/synthetic-version/pages/114.png";
  detailOutput = `## 病历分析报告\n\n临床状态：待药师审核\n原文：${path}\n引文：合成引文`;
  const view = render(<Page />);
  fireEvent.click(await view.findByRole("button", { name: "查看详情" }));
  await view.findByText(/原文：病历第 114 页/);
  assert.doesNotMatch(view.container.textContent || "", /待药师审核|\/api\/v1/);
  const disclosure = view.getByText("技术详情").closest("details")!;
  disclosure.open = true;
  fireEvent(disclosure, new Event("toggle"));
  assert.ok(await view.findByText(path));
  assert.match(view.container.textContent || "", /引文：合成引文/);
});

test("opens current audit details with an unknown status and shows the output without a result label", async () => {
  currentStatus = "legacy_unknown";
  window.history.replaceState({}, "", "/audits");
  const view = render(<Page />);
  fireEvent.click(await view.findByRole("button", { name: "查看详情" }));
  await view.findByText("合成运行输出");
  assert.ok(calls.some((call) => call.path === "run-new"));
  assert.equal(within(view.getByRole("table")).queryByText(/已完成|没跑完|未见问题|没有记录检查结论/), null);
});

for (const kind of ["check", "other"] as const) test(`uses the saved ${kind} facts both in the audit row and when expanded`, async () => {
  currentFacts = { kind, state: "complete", needs_manual: true };
  window.history.replaceState({}, "", "/audits");
  const view = render(<Page />);
  assert.ok(await view.findByRole("cell", { name:"需人工核对" }));
  fireEvent.click(view.getByRole("button", { name: "查看详情" }));
  await view.findByText("合成运行输出");
  assert.equal(within(view.getByRole("table")).queryByText("已完成"), null);
  assert.equal(view.queryByText("这次没有记录检查结论"), null);
});

test("opens historical details for unknown and successful executions", async () => {
  window.history.replaceState({}, "", "/audits?view=review");
  const view = render(<Page />);
  const unknown = (await view.findByRole("cell", { name: "2" })).closest("tr")!;
  assert.ok(calls.some((call) => call.path === "skills-review"));
  assert.equal(within(unknown).queryByText(/已完成|没跑完|未见问题/), null);
  fireEvent.click(unknown);
  const detail = unknown.nextElementSibling as HTMLElement;
  assert.ok(within(detail).getByText("技术详情"));
  assert.equal(within(detail).queryByText("这次没有记录检查结论"), null);
  fireEvent.click(view.getByRole("cell", { name: "3" }).closest("tr")!);
  await waitFor(() => assert.ok(view.getByText("已完成")));
  assert.equal(view.queryByText("这次没有记录检查结论"), null);
});

test("current and historical audit rows display their projected operator and masked object", async () => {
  window.history.replaceState({}, "", "/audits");
  let view = render(<Page />);
  const current = (await view.findByRole("cell", { name: "合成运行人" })).closest("tr")!;
  assert.ok(view.getByRole("columnheader", { name: "运行人" }));
  assert.ok(view.getByRole("columnheader", { name: "对象" }));
  assert.ok(within(current).getByRole("cell", { name: "病历原件" }));
  cleanup();

  includeHistoricalSubjects = true;
  window.history.replaceState({}, "", "/audits?view=review");
  view = render(<Page />);
  const historical = (await view.findByRole("cell", { name: "历史运行人" })).closest("tr")!;
  assert.ok(view.getByRole("columnheader", { name: "运行人" }));
  assert.ok(view.getByRole("columnheader", { name: "对象" }));
  assert.ok(within(historical).getByRole("cell", { name: "病案号 MC04***" }));
  assert.doesNotMatch(view.container.outerHTML, /MC040000|PRIVATE_UPLOAD|PRIVATE_SNAPSHOT/);
});

test("keeps an existing document access location without exposing the uploaded case filename", async () => {
  window.history.replaceState({}, "", "/audits?view=document-access");
  const view = render(<Page />);
  await view.findByText("第 3 页");
  assert.ok(view.getByRole("columnheader", { name: "原文来源" }));
  assert.equal(view.getAllByText("病历原件").length, 1);
  assert.ok(view.getByRole("link", { name: "查看运行" }));
  assert.ok(!view.container.outerHTML.includes(syntheticFilename));
  for (const disclosure of view.container.querySelectorAll("details")) {
    disclosure.open = true;
    fireEvent(disclosure, new Event("toggle"));
  }
  await waitFor(() => assert.ok(!view.container.outerHTML.includes(syntheticFilename)));
});

import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { PatientRecordRun } from "@/lib/api";
import type { RunResultFacts } from "@/lib/run-result-status";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of ["window", "document", "navigator", "localStorage", "HTMLElement", "Element", "Node", "MutationObserver", "Event", "MouseEvent"]) {
  Object.defineProperty(globalThis, name, { value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name], configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });

function run(id: string, status: string, facts?: RunResultFacts): PatientRecordRun & { result_status_facts?: RunResultFacts } {
  return {
    run_id: id, skill_id: id, skill_name: id, skill_version_id: "skill-version", version_label: "",
    encounter_id: "encounter", version_id: "record-version", upload_sequence: 1,
    created_at: "2026-11-24T01:00:00Z", ended_at: null, status, report_status: status,
    record_version_status: "active", record_evidence_status: null, basis_status: null, clinical_review_status: null,
    issue_count: 37, conclusion: "旧内部标签", result_status_facts: facts,
  };
}

const problem = run("示例检查", "success", { kind: "check", state: "incomplete", has_issues: true, needs_manual: true, summary: "合成药品 · 适应证" });
const older = run("历史检查", "success", { kind: "check", state: "complete", can_claim_clear: true });
const existing = [
  { ...problem, history_count: 2, published_version_number: 4 }, run("旧运行", "success"),
  run("示例文书", "success", { kind: "other", state: "complete" }),
  run("停止的运行", "cancelled", { kind: "check", state: "incomplete", summary: "本次运行已停止" }),
  { ...run("未知状态", "legacy-status"), record_evidence_status: "partial" as const },
  run("需要核对", "success", { kind: "check", state: "coverage_unknown" }),
  run("空状态", ""),
];
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = { id: apiPath, filename: apiPath, loaded: true, exports: {
  ...require(apiPath),
  listPatientRecordRuns: async (_id: string, _size: number, _offset: number, params: { skillId?: string }) =>
    params.skillId ? { items: [older, problem], total: 2 } : { items: existing, total: existing.length },
} } as never;

test("record results use shared check priority, keep reasons readable and retain older results by ID", async () => {
  const { render, screen, fireEvent, cleanup, within } = await import("@testing-library/react");
  const { RecordRunResults } = await import("./RecordRunSection");
  try {
    render(<RecordRunResults encounterId="encounter" />);
    await screen.findAllByText("有问题");
    assert.ok(screen.getByRole("heading", { name: "这份病历的检查结果" }));
    assert.ok(screen.getAllByText("合成药品 · 适应证").length);
    assert.ok(screen.getAllByText("有部分内容没查全。").length);
    assert.ok(screen.getAllByText("有部分内容需要人工核对。").length);
    assert.doesNotMatch(document.body.textContent ?? "", /37 项|旧内部标签/);
    fireEvent.click(screen.getByText("查看全部运行（7）"));
    assert.equal(screen.queryByText("这次没有记录检查结论"), null);
    assert.ok(screen.getAllByText("未完成").length);
    for (const name of ["未知状态", "空状态"]) {
      const row = screen.getByText(name).closest("li")!;
      assert.doesNotMatch(row.textContent ?? "", /进行中|有问题|未完成|需人工|未见问题|已完成|legacy-status/);
      assert.ok(within(row).getByRole("link", { name: "查看结果" }));
    }
    assert.ok(screen.getAllByText("本次运行已停止").length);
    assert.ok(within(screen.getByText("需要核对").closest("li")!).getByText("有部分内容需要人工核对。"));
    assert.ok(within(screen.getByText("未知状态").closest("li")!).getByText("已有部分结果，仍有出处需要核对。"));
    const other = screen.getByText("示例文书").closest("li")!;
    assert.equal(within(other).queryByText("这次没有记录检查结论"), null);
    fireEvent.click(screen.getByRole("button", { name: "历史 1 次" }));
    await screen.findByText("未见问题");
    assert.equal(screen.getAllByRole("link", { name: "查看结果" }).filter(link =>
      link.getAttribute("href") === "/skill-runs/" + encodeURIComponent(older.run_id)).length, 1);
  } finally { cleanup(); }
});

for (const role of ["admin", "member"] as const) {
  test(`record history version details respect the ${role} role from AuthProvider`, async () => {
    const { render, screen, fireEvent, cleanup, within } = await import("@testing-library/react");
    const { AppRouterContext } = await import("next/dist/shared/lib/app-router-context.shared-runtime");
    const { AuthProvider, useAuth } = await import("@/lib/auth-context");
    const { RecordRunResults } = await import("./RecordRunSection");
    const originalFetch = globalThis.fetch;
    globalThis.fetch = async (url) => {
      assert.match(String(url), /\/auth\/me$/);
      return Response.json({ data: { user_id: role, username: role, role } });
    };
    const router = { back() {}, forward() {}, prefetch() {}, push() {}, replace() {}, refresh() {} };
    function SignedIn() {
      const { loading, user } = useAuth();
      return loading ? null : <><span>{user?.role}</span><RecordRunResults encounterId="encounter" /></>;
    }
    try {
      render(<AppRouterContext.Provider value={router}><AuthProvider><SignedIn /></AuthProvider></AppRouterContext.Provider>);
      await screen.findByText(role);
      const all = (await screen.findByText("查看全部运行（7）")).closest("details")!;
      all.open = true;
      fireEvent(all, new dom.window.Event("toggle"));
      const row = (await within(all).findByText("示例检查")).closest("li")!;
      const result = within(row);
      const versions = "能力第 4 版 · 病历第 1 版";
      assert.equal(result.queryByText(versions), null);
      if (role === "admin") {
        const technical = result.getByText("技术详情").closest("details")!;
        assert.equal(technical.open, false);
        technical.open = true;
        fireEvent(technical, new dom.window.Event("toggle"));
        assert.ok(await result.findByText(versions));
      } else {
        assert.equal(result.queryByText("技术详情"), null);
      }
    } finally {
      cleanup();
      globalThis.fetch = originalFetch;
    }
  });
}

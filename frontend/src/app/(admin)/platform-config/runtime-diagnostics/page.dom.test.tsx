import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { mock, setRole } from "@/components/chat/entry-audit-test-support";
import type { RuntimeDiagnosticReport } from "@/lib/api";

Object.defineProperty(globalThis, "self", { value: window, configurable: true });
const reads: string[] = [];
let report: Pick<RuntimeDiagnosticReport, "ok" | "run_family" | "blockers" | "warnings" | "next_actions"> & {
  diagnosis: Pick<RuntimeDiagnosticReport["diagnosis"], "category">;
};
function resetReport() {
  report = { ok: false, run_family: "not_found", diagnosis: { category: "not_found" }, blockers: [], warnings: [], next_actions: [] };
}
resetReport();
mock("@/lib/api", {
  fetchRuntimeDiagnostic: async (id: string) => {
    reads.push(id);
    return report;
  },
});
mock("@/lib/auth-context", {
  useAuth: () => ({ user: { role: "admin" } }),
  useOptionalAuth: () => ({ user: { role: "admin" }, loading: false }),
});
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: React.PropsWithChildren) => <main>{children}</main> });
const Page = require("./page").default;
const { cleanup, render } = require("@testing-library/react") as typeof import("@testing-library/react");
afterEach(() => { cleanup(); reads.length = 0; resetReport(); setRole("admin"); });

for (const [returnTo, expected] of [
  ["/audits?status=success", "/audits?status=success"],
  ["/skill-runs/run-demo?from=recent", "/skill-runs/run-demo?from=recent"],
  ["//external.invalid/audits", "/skill-runs"],
]) {
  test("opens the run from the query and uses the normalized return destination " + expected, async () => {
    window.history.replaceState({}, "", "/platform-config/runtime-diagnostics?" + new URLSearchParams({ run_id: "run-demo", returnTo }));
    const view = render(<Page />);
    await view.findByText("没有找到该运行记录");
    assert.deepEqual(reads, ["run-demo"]);
    assert.equal(view.getByRole("link", { name: "返回" }).getAttribute("href"), expected);
  });
}

for (const [ok, category, title, tone] of [
  [true, "ok", "运行诊断未发现问题。", "bg-success-bg"],
  [false, "general_failed", "这次运行未完成，请核对下方原因。", "bg-danger-bg"],
  [false, "in_progress", "运行仍在进行", "bg-warning-bg"],
] as const) {
  test("shows the matching diagnostic conclusion and color for " + category, async () => {
    const reason = "运行时需要的资料未能读取。";
    report = {
      ...report, ok, run_family: "internal_general_run", diagnosis: { category },
      blockers: category === "general_failed" ? [reason] : [],
    };
    window.history.replaceState({}, "", "/platform-config/runtime-diagnostics?run_id=run-demo");
    const view = render(<Page />);
    const conclusion = await view.findByText(title);
    assert.ok(conclusion.parentElement?.classList.contains(tone));
    assert.equal(Boolean(view.queryByText(reason)), category === "general_failed");
    assert.equal(view.queryByText(/^未这次/), null);
  });
}

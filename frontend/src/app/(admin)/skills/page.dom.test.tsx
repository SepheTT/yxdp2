import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import React from "react";
import { mock, role, setRole } from "@/components/chat/entry-audit-test-support";
import type { SkillItem } from "@/lib/api";

Object.defineProperty(globalThis, "self", { value: window, configurable: true });
const requests: Array<{ include_run_summary?: boolean; status?: string }> = [];
const scenarios = [
  ["环境未就绪的能力", "runtime_not_ready", "运行环境还没准备好，请查看能力运行环境。"],
  ["缺少运行资料的能力", "no_bound_files", "这项能力还没有绑定运行所需的文件。"],
  ["需要修复的能力", "drift_repair_required", "能力配置需要修复，请检查能力设置。"],
  ["原因未记录的能力", "synthetic_unknown", "当前运行条件未满足，请检查能力设置。"],
] as const;
const skills = [
  ...scenarios.map(([skill_name, run_block_reason]) => ({ skill_name, status: "published", can_run: false, run_block_reason })),
  { skill_name: "可运行的能力", status: "published", can_run: true },
  { skill_name: "未返回运行摘要的能力", status: "published" },
  { skill_name: "未发布的能力", status: "draft", can_run: false, run_block_reason: "not_published" },
  { skill_name: "已下线的能力", status: "archived", can_run: false, run_block_reason: "archived" },
].map((item, index) => ({
  ...item, skill_id: "example-" + index, skill_category: "general", updated_at: "2026-11-24T00:00:00Z",
})) as SkillItem[];

mock("@/lib/api", {
  listSkills: async (query: (typeof requests)[number]) => {
    requests.push(query);
    return skills.filter((skill) => !query.status || skill.status === query.status);
  },
});
mock("@/lib/auth-context", { useOptionalAuth: () => ({ user: { role }, loading: false }) });
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: React.PropsWithChildren) => <main>{children}</main> });
const Page = require("./page").default;
const { cleanup, fireEvent, render, waitFor, within } = require("@testing-library/react") as typeof import("@testing-library/react");
afterEach(() => { cleanup(); requests.length = 0; setRole("admin"); });

test("shows the list run-block reason in plain language and opens raw codes only in technical details", async () => {
  window.history.replaceState({}, "", "/skills");
  const view = render(<Page />);
  for (const [name, code, reason] of scenarios) {
    const row = (await view.findByText(name)).closest("tr")!;
    assert.ok(within(row).getByText("暂不可运行"));
    assert.ok(within(row).getByText(reason));
    assert.equal(within(row).queryByText(code, { exact: false }), null);
    const details = row.querySelector("details")!;
    details.open = true;
    fireEvent(details, new Event("toggle"));
    await within(details).findByText(code, { exact: false });
  }
  for (const [name, label] of [
    ["可运行的能力", "已发布"], ["未返回运行摘要的能力", "已发布"], ["未发布的能力", "草稿"], ["已下线的能力", "已下线"],
  ]) {
    assert.ok(within(view.getByText(name).closest("tr")!).getByText(label));
  }
  assert.equal(requests.length, 1);
  assert.equal(requests[0]?.include_run_summary, true);
  assert.equal(requests[0]?.status, undefined);
  const statusFilter = view.getAllByRole("combobox").find((button) => button.textContent === "全部状态");
  assert.ok(statusFilter);
  fireEvent.keyDown(statusFilter, { key: "ArrowDown" });
  fireEvent.click(await view.findByRole("option", { name: "暂不可运行" }));
  fireEvent.click(view.getByRole("button", { name: "查询" }));
  await waitFor(() => assert.equal(requests[requests.length - 1]?.status, "published"));
  await waitFor(() => assert.equal(view.getAllByRole("row").length, scenarios.length + 1));
  for (const [name] of scenarios) assert.ok(view.getByText(name));
  assert.equal(view.queryByText("可运行的能力"), null);
});

test("keeps the plain reason visible when technical details are unavailable", async () => {
  setRole("member");
  window.history.replaceState({}, "", "/skills");
  const view = render(<Page />);
  const [name, code, reason] = scenarios[0];
  const row = (await view.findByText(name)).closest("tr")!;
  assert.ok(within(row).getByText(reason));
  assert.equal(within(row).queryByText(code, { exact: false }), null);
  assert.equal(row.querySelector("details"), null);
});

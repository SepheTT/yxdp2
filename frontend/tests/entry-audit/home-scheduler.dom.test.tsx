import { React, mock } from "./dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
let chat = false;
let role = "admin";
let status = "cancelled";
let hasRun = true;
const router = { push() {}, replace() {} };
mock("next/navigation", { useParams: () => ({ taskId: "task" }), useRouter: () => router });
mock("next/link", { __esModule: true, default: ({ href, children, ...rest }: any) => <a href={href} {...rest}>{children}</a> });
mock("@/lib/auth-context", { useAuth: () => ({ user: { role, user_id: "owner" } }) });
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: any) => <main>{children}</main> });
mock("@/components/scheduled-tasks/TaskDialog", { TaskDialog: () => null });
mock("@/lib/api", {
  getFeatureFlagsResult: async () => ({ flags: { chat, skill_market: false, skill_studio: false } }),
  listSkillRuns: async () => ({ items: [], total: 0 }), getFeatureFlags: async () => ({ scheduler: true }),
  getScheduledTask: async () => ({ task_id: "task", task_name: "测试定时任务", skill_id: "skill", skill_name: "能力", creator_id: "owner", is_active: false, total_runs: 1, total_failures: 0, trigger_type: "cron", cron_expression: "0 8 * * *", notify_on: "never", input_text: "", last_run_status: status, recent_runs: [{ run_id: hasRun ? "run" : "", error: hasRun ? null : "合成失败：未创建运行", status, started_at: "2026-10-01T00:00:00Z", runtime_mode: "default" }] }),
});
const { render, waitFor, cleanup } = require("@testing-library/react");
const Home = require("@/app/page").default;
const Management = require("@/app/(admin)/platform-config/page").default;
const Task = require("@/app/(reviewer)/scheduled-tasks/[taskId]/page").default;
const { getSkillRunStatusMeta } = require("@/components/skill-run/skillRunStatus");
afterEach(() => { cleanup(); hasRun = true; role = "admin"; chat = false; });
for (const currentRole of ["admin", "member", "viewer"]) {
  for (const enabled of [false, true]) test(`B15 ${currentRole} chat=${enabled}: home content only offers run navigation`, async () => {
    role = currentRole; chat = enabled; const v = render(<Home />);
    await v.findByText("暂无你发起的运行可以查看。");
    assert.equal(v.getByRole("link", { name: "查看全部运行记录" }).getAttribute("href"), "/skill-runs");
    assert.equal(v.container.querySelector('a[href="/chat"]'), null);
    assert.equal(v.queryByText("新建对话"), null);
    assert.equal(v.container.querySelector('a[href="/skill-assets"]'), null);
  });
}
test("B17 management content publication uses the actual destination title and is admin only", async () => {
  let v = render(<Management />);
  const link = await v.findByRole("link", { name: /^内容发布/ });
  assert.equal(link.getAttribute("href"), "/skill-assets");
  assert.equal(v.queryByText("能力资产"), null);
  for (const currentRole of ["member", "viewer"]) {
    cleanup(); role = currentRole; v = render(<Management />);
    assert.equal(v.queryByRole("link", { name: /^内容发布/ }), null);
    assert.equal(v.queryByRole("heading", { name: "管理中心" }), null);
  }
});
for (const currentStatus of ["queued", "running", "cancel_requested", "cancelled", "partial_failed", "blocked", "failed", "success"]) {
  test(`B19 ${currentStatus} labels recent run and last run consistently`, async () => {
    status = currentStatus; const v = render(<Task />);
    const label = getSkillRunStatusMeta(status).label;
    await waitFor(() => assert.equal(v.getAllByText(label, { exact: true }).length, 2));
    if (!["failed", "partial_failed"].includes(status)) assert.equal(v.queryByText("失败", { exact: true }), null);
    assert.equal(v.queryByText(status, { exact: true }), null);
  });
}

test("run control schedule history links to uniform details and preserves source", async () => {
  const v = render(<Task />);
  await waitFor(() => assert.equal(v.getByRole('link', {name:'查看运行详情'}).getAttribute('href'), '/skill-runs/run?returnTo=%2Fscheduled-tasks%2Ftask'));
});

test("schedule history without a run displays its reason without a run link", async () => {
  hasRun=false; const v=render(<Task />);
  await waitFor(() => assert.ok(v.getAllByText('合成失败：未创建运行').length));
  assert.equal(v.queryByRole('link',{name:'查看运行详情'}),null);
  assert.equal(v.getByRole('button',{name:'展开详情'}).disabled,true);
});

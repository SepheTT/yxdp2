import { React, mock } from "./dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
let chat = false;
let role = "admin";
let status = "cancelled";
const redirects: string[] = [];
const router = { push() {}, replace(href: string) { redirects.push(href); } };
mock("next/navigation", { useParams: () => ({ taskId: "task" }), useRouter: () => router });
mock("next/link", { __esModule: true, default: ({ href, children, ...rest }: any) => <a href={href} {...rest}>{children}</a> });
mock("@/lib/auth-context", { useAuth: () => ({ user: { role, user_id: "owner" } }) });
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: any) => <main>{children}</main> });
mock("@/components/scheduled-tasks/TaskDialog", { TaskDialog: () => null });
mock("@/lib/api", {
  getFeatureFlagsResult: async () => ({ flags: { chat, skill_market: false, skill_studio: false } }),
  listSkillRuns: async () => ({ items: [] }), getFeatureFlags: async () => ({ scheduler: true }),
  getScheduledTask: async () => ({ task_id: "task", task_name: "测试定时任务", skill_id: "skill", skill_name: "能力", creator_id: "owner", is_active: false, total_runs: 1, total_failures: 0, trigger_type: "cron", cron_expression: "0 8 * * *", notify_on: "never", input_text: "", last_run_status: status, recent_runs: [{ run_id: "run", status, started_at: "2026-10-01T00:00:00Z", runtime_mode: "default" }] }),
});
const { render, waitFor, cleanup } = require("@testing-library/react");
const Home = require("@/app/page").default;
const Task = require("@/app/(reviewer)/scheduled-tasks/[taskId]/page").default;
const { getSkillRunStatusMeta } = require("@/components/skill-run/skillRunStatus");
afterEach(() => { cleanup(); role = "admin"; chat = false; redirects.length = 0; });
for (const currentRole of ["admin", "member", "viewer"]) {
  for (const enabled of [false, true]) test(`B15 ${currentRole} chat=${enabled}: / 收口与 chat 开关同源`, async () => {
    role = currentRole; chat = enabled; redirects.length = 0; const v = render(<Home />);
    // 改版后 / 是"入口收口页"（app/page.tsx:131-157）：chat 开关一开就直接 replace("/chat")，
    // 老首页不再渲染（所以这里断言的是**跳转**，不再是首页上的 /chat 入口链接）。
    // 判定谓词与 AuthGuard 同源（registry 里 agents.chat 的 audience 含 viewer），三种角色一致。
    if (enabled) {
      await waitFor(() => assert.ok(redirects.includes("/chat")));
      assert.ok(redirects.every((href) => href === "/chat"));
      assert.equal(v.queryByText("还没有最近任务"), null);
      assert.equal(v.queryByText("直接说需求"), null);
    } else {
      await waitFor(() => assert.ok(v.getByText("还没有最近任务")));
      assert.equal(redirects.length, 0);
      assert.equal(v.container.querySelectorAll('a[href="/chat"]').length, 0);
      assert.equal(v.queryByText("直接说需求"), null);
    }
  });
}
test("B17 home content publication uses the actual destination title and is admin only", async () => {
  let v = render(<Home />);
  await waitFor(() => assert.ok(v.getByRole("link", { name: "内容发布" })));
  assert.equal(v.getByRole("link", { name: "内容发布" }).getAttribute("href"), "/skill-assets");
  assert.equal(v.queryByText("能力资产"), null);
  cleanup(); role = "member"; v = render(<Home />);
  assert.equal(v.queryByRole("link", { name: "内容发布" }), null);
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

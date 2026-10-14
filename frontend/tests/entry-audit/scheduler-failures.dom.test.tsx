import { React, mock } from "./dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
let skillsFailure = false;
let emptySkills = false;
let cronStatus = 0;
let role = "member";
class ApiRequestError extends Error { constructor(public status: number) { super("request failed"); } }
mock("@/lib/auth-context", { useAuth: () => ({ user: { role } }) });
mock("@/lib/api", {
  ApiRequestError,
  listSelectableScheduledSkills: async () => { if (skillsFailure) throw new ApiRequestError(403); return emptySkills ? [] : [{ skill_id: "skill", skill_name: "已发布能力" }]; },
  previewCron: async () => { if (cronStatus) throw new ApiRequestError(cronStatus); return { next_runs: ["2026-10-20T08:00:00Z"] }; },
});
const { render, fireEvent, waitFor, cleanup } = require("@testing-library/react");
const { TaskDialog } = require("@/components/scheduled-tasks/TaskDialog");
afterEach(() => { cleanup(); skillsFailure = emptySkills = false; cronStatus = 0; role = "member"; });
function mount(task: any = null) { return render(<TaskDialog open onOpenChange={() => {}} task={task} onSuccess={() => {}} />); }
for (const edit of [false, true]) {
  test(`B10 ${edit ? "edit" : "create"} denied capability list differs from empty and retries`, async () => {
    skillsFailure = true;
    const v = mount(edit ? { task_id: "task", task_name: "任务", skill_id: "skill", trigger_type: "cron", cron_expression: "0 8 * * *" } : null);
    await waitFor(() => assert.match(document.body.textContent || "", /加载能力列表失败/));
    assert.equal(v.queryByText(/暂无可选能力/), null);
    assert.equal(v.getByRole("button", { name: edit ? "保存" : "创建定时任务" }).disabled, true);
    skillsFailure = false; fireEvent.click(v.getByRole("button", { name: "重试加载能力" }));
    await waitFor(() => assert.equal(v.queryByText(/加载能力列表失败/), null));
    assert.equal(v.getByRole("button", { name: edit ? "保存" : "创建定时任务" }).disabled, false);
  });
}
test("B10 normal empty list explains no selectable capability", async () => {
  emptySkills = true; const v = mount();
  await waitFor(() => assert.ok(v.getByText(/暂无可选能力/)));
  assert.equal(v.queryByText(/加载能力列表失败/), null);
});
for (const [status, message] of [[422, "Cron 表达式无效"], [503, "加载 Cron 预览失败"], [403, "加载 Cron 预览失败"]] as const) {
  test(`B10 cron ${status} is explained, retry recovers`, async () => {
    cronStatus = status; const v = mount();
    await waitFor(() => assert.ok(v.getByText(new RegExp(message))), { timeout: 2000 });
    cronStatus = 0; fireEvent.click(v.getByRole("button", { name: "重试 Cron 预览" }));
    await waitFor(() => assert.ok(v.getByText(/接下来：/)), { timeout: 2000 });
    assert.equal(v.queryByText(new RegExp(message)), null);
  });
}

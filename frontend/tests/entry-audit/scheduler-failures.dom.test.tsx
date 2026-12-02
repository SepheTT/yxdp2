import { React, mock } from "./dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import type { ScheduledTask, ScheduledTaskListResponse, SelectableScheduledSkill } from "@/lib/api";
let skillsFailure = false;
let emptySkills = false;
let cronStatus = 0;
let role = "member";
let exactAllowed = true;
let catalogCalls = 0;
let listStatuses: string[] = [];
let listResponse: ((status: string) => Promise<ScheduledTaskListResponse>) | undefined;
let deleteResponse: ((taskId: string) => Promise<void>) | undefined;
let exactResponse: Promise<SelectableScheduledSkill[]> | undefined;
const router = { push() {}, replace() {} };
const params = new URLSearchParams();
mock("next/navigation", { useRouter: () => router, useSearchParams: () => params });
mock("@/components/layout/header", { Header: ({ children }: React.PropsWithChildren) => <header>{children}</header> });
mock("@/components/layout/main", { Main: ({ children }: React.PropsWithChildren) => <main>{children}</main> });
let saved: Record<string, unknown>[] = [];
class ApiRequestError extends Error { constructor(public status: number) { super("request failed"); } }
mock("@/lib/auth-context", { useAuth: () => ({ user: { role, user_id: "actor" } }) });
mock("@/lib/api", {
  ApiRequestError,
  listSelectableScheduledSkills: async (target?: { skill_version_id: string }) => {
    if (target && exactResponse) return exactResponse;
    if (target) return exactAllowed ? [{
      skill_id: "skill", skill_name: "已锁定文字版", skill_version_id: target.skill_version_id,
      requires_input_text: true, supports_sandbox_settings: true,
    }] : [];
    catalogCalls++;
    if (skillsFailure) throw new ApiRequestError(403);
    return emptySkills ? [] : [{
      skill_id: "skill", skill_name: "已发布能力", skill_version_id: "default-version",
      requires_input_text: false, supports_sandbox_settings: false,
    }];
  },
  getFeatureFlags: async () => ({ scheduler: true }),
  listScheduledTasks: async ({ status }: { status: string }) => {
    listStatuses.push(status);
    if (listResponse) return listResponse(status);
    return { items: [], total: 0, distinct_skills: [{ skill_id: "history-item", skill_name: "旧任务能力" }] };
  },
  deleteScheduledTask: async (taskId: string) => deleteResponse?.(taskId),
  updateScheduledTask: async (_id: string, body: Record<string, unknown>) => { saved.push(body); },
  previewCron: async () => { if (cronStatus) throw new ApiRequestError(cronStatus); return { next_runs: ["2026-10-20T08:00:00Z"] }; },
});
const { render, fireEvent, waitFor, cleanup, act, within } = require("@testing-library/react");
const { useSelectableScheduledSkills } = require("@/components/scheduled-tasks/selectable");
const { TaskDialog } = require("@/components/scheduled-tasks/TaskDialog");
afterEach(() => {
  cleanup();
  for (const key of [...params.keys()]) params.delete(key);
  skillsFailure = emptySkills = false;
  cronStatus = 0;
  role = "member";
  exactAllowed = true;
  saved = [];
  catalogCalls = 0;
  listStatuses = [];
  listResponse = undefined;
  deleteResponse = undefined;
  exactResponse = undefined;
});
function mount(task: any = null) {
  function Entry() {
    const catalog = useSelectableScheduledSkills("actor", true);
    return <TaskDialog open onOpenChange={() => {}} task={task} catalog={catalog} onSuccess={() => {}} />;
  }
  return render(<Entry />);
}
for (const edit of [false, true]) {
  test(`B10 ${edit ? "edit" : "create"} denied capability list differs from empty and retries`, async () => {
    skillsFailure = true;
    const v = mount(edit ? { task_id: "task", task_name: "任务", skill_id: "skill", trigger_type: "cron", cron_expression: "0 8 * * *" } : null);
    await waitFor(() => assert.match(document.body.textContent || "", /加载能力列表失败/));
    assert.equal(v.queryByText(/暂无可选能力/), null);
    assert.equal(v.getByRole("button", { name: edit ? "保存" : "创建任务" }).disabled, true);
    skillsFailure = false; fireEvent.click(v.getByRole("button", { name: "重试加载能力" }));
    await waitFor(() => {
      assert.ok(!v.queryByText(/加载能力列表失败|正在加载可选能力/));
      assert.equal(v.getByRole("button", { name: edit ? "保存" : "创建任务" }).disabled, !edit);
    });
  });
}
test("B10 normal empty list explains no selectable capability", async () => {
  emptySkills = true; const v = mount();
  await waitFor(() => assert.ok(v.getByText(/暂无可选能力/)));
  assert.equal(v.queryByText(/加载能力列表失败/), null);
});
for (const [status, message] of [[422, "重复规则无效"], [503, "加载执行时间预览失败"], [403, "加载执行时间预览失败"]] as const) {
  test(`B10 cron ${status} is explained, retry recovers`, async () => {
    cronStatus = status; const v = mount();
    await waitFor(() => assert.ok(v.getByText(new RegExp(message))), { timeout: 2000 });
    cronStatus = 0; fireEvent.click(v.getByRole("button", { name: "重试执行时间预览" }));
    await waitFor(() => assert.ok(v.getByText(/接下来：/)), { timeout: 2000 });
    assert.equal(v.queryByText(new RegExp(message)), null);
  });
}

const pinned = { task_id: "task", task_name: "原任务", skill_id: "skill", skill_version_id: "old",
  network_enabled: true,
  trigger_type: "interval", interval_seconds: 3661, input_text: "同一段文字",
  max_retries: 0, retry_delay_seconds: 60, timeout_seconds: 600, notify_on: "failure" };
test("locked text version can be edited when the generic catalog is empty", async () => {
  emptySkills = true;
  role = "admin";
  const v = mount(pinned);
  await waitFor(() => assert.ok(v.getByText("已锁定文字版")));
  assert.equal(v.queryByLabelText("一次代码运行最长时间（秒）"), null);
  fireEvent.click(v.getByRole("button", { name: "高级设置" }));
  assert.equal(v.getByLabelText("一次代码运行最长时间（秒）").value, "600");
  const network = v.getByRole("switch", { name: "为本任务额外开启联网" });
  assert.equal(network.getAttribute("aria-checked"), "true");
  fireEvent.click(network);
  fireEvent.click(v.getByRole("button", { name: "保存" }));
  await waitFor(() => assert.equal(saved.length, 1));
  assert.equal(saved[0].interval_seconds, 3661);
  assert.equal(saved[0].skill_id, "skill");
  assert.equal(saved[0].input_text, "同一段文字");
  assert.equal(saved[0].network_enabled, false);
});
test("available default never silently replaces an invalid locked version", async () => {
  exactAllowed = false;
  const v = mount(pinned);
  await waitFor(() => assert.ok(v.getByText(/原版本已无法定时运行/)));
  assert.equal(v.getByRole("button", { name: "保存" }).disabled, true);
  fireEvent.click(v.getByRole("button", { name: "高级设置" }));
  assert.equal(v.queryByLabelText("为本任务额外开启联网"), null);
  assert.equal(v.queryByLabelText("一次代码运行最长时间（秒）"), null);
});

test("M6 page distinguishes a failed catalog, real zero and a nonempty catalog without tasks", async () => {
  const Page = require("@/app/(reviewer)/scheduled-tasks/page").default;
  skillsFailure = true;
  const v = render(<Page />);
  await waitFor(() => assert.ok(v.getByText("暂时无法加载可选能力")));
  assert.equal(v.queryByText(/暂无能定时运行的能力/), null);
  assert.equal(v.queryByRole("button", { name: "新建定时任务" }), null);
  skillsFailure = false;
  emptySkills = true;
  fireEvent.click(v.getByRole("button", { name: "重试加载能力" }));
  await v.findByText("暂无能定时运行的能力，请联系管理员开通。");
  assert.equal(v.queryByText("暂时无法加载可选能力"), null);
  assert.equal(v.queryByRole("button", { name: "新建定时任务" }), null);
  emptySkills = false;
  fireEvent.click(v.getByRole("button", { name: "刷新" }));
  await v.findByText("还没有定时任务，可以新建一个。");
  assert.equal(v.queryByText(/暂无能定时运行的能力/), null);
  assert.equal(v.getAllByRole("button", { name: "新建定时任务" }).length, 1);
  const before = catalogCalls;
  fireEvent.click(v.getByRole("button", { name: "新建定时任务" }));
  assert.ok(v.getByRole("combobox", { name: "选择能力 *" }));
  assert.equal(catalogCalls, before);
  fireEvent.click(v.getByRole("button", { name: "取消" }));
  fireEvent.click(v.getByRole("button", { name: "查看已下线任务历史" }));
  await waitFor(() => assert.equal(listStatuses.at(-1), "history"));
  fireEvent.click(v.getByRole("button", { name: "返回当前任务" }));
  await waitFor(() => assert.equal(listStatuses.at(-1), "current"));
});


function deferred<T>() {
  let resolve!: (value: T) => void;
  let reject!: (error: Error) => void;
  const promise = new Promise<T>((done, fail) => { resolve = done; reject = fail; });
  return { promise, resolve, reject };
}

function taskList(name: string): ScheduledTaskListResponse {
  return {
    items: [{
      ...pinned, task_id: name, task_name: name, skill_name: "合成能力",
      skill_version_id: null, is_active: true, total_runs: 0, total_failures: 0,
    } as ScheduledTask],
    total: 1,
    distinct_skills: [],
  };
}

for (const intent of ["新建", "编辑"]) {
  test(`待处理的发布交接不会覆盖主动${intent}的表单`, async () => {
    params.set("skill_id", "handoff-skill");
    params.set("skill_version_id", "handoff-version");
    const handoff = deferred<SelectableScheduledSkill[]>();
    exactResponse = handoff.promise;
    listResponse = async () => taskList("待编辑任务");
    const Page = require("@/app/(reviewer)/scheduled-tasks/page").default;
    const v = render(<Page />);
    if (intent === "新建") {
      fireEvent.click(await v.findByRole("button", { name: "新建定时任务" }));
    } else {
      const row = await v.findByRole("row", { name: /待编辑任务/ });
      fireEvent.keyDown(within(row).getByRole("button", { name: "" }), { key: "Enter" });
      fireEvent.click(await v.findByRole("menuitem", { name: "编辑" }));
    }
    const name = await v.findByRole("textbox", { name: /任务名称/ });
    fireEvent.change(name, { target: { value: "我填写的任务名称" } });
    await act(async () => handoff.resolve([{
      skill_id: "handoff-skill", skill_name: "迟到的交接能力", skill_version_id: "handoff-version",
      requires_input_text: false, supports_sandbox_settings: false,
    }]));
    assert.equal(v.getByRole("textbox", { name: /任务名称/ }).value, "我填写的任务名称");
    assert.ok(v.getByRole("dialog", { name: intent === "新建" ? "新建定时任务" : "编辑定时任务" }));
    assert.equal(v.queryByText("迟到的交接能力"), null);
  });
}

test("逆序响应不会把已下线任务填回当前列表", async () => {
  const history = deferred<ScheduledTaskListResponse>();
  listResponse = (status) => status === "history" ? history.promise : Promise.resolve(taskList("当前任务甲"));
  const Page = require("@/app/(reviewer)/scheduled-tasks/page").default;
  const v = render(<Page />);
  await v.findByRole("button", { name: "当前任务甲" });
  fireEvent.click(v.getByRole("button", { name: "查看已下线任务历史" }));
  await waitFor(() => assert.equal(listStatuses.at(-1), "history"));
  fireEvent.click(v.getByRole("button", { name: "返回当前任务" }));
  await waitFor(() => assert.equal(listStatuses.at(-1), "current"));
  await act(async () => history.resolve(taskList("已下线历史任务乙")));
  assert.ok(v.getByRole("button", { name: "当前任务甲" }));
  assert.equal(v.queryByRole("button", { name: "已下线历史任务乙" }), null);
});

test("历史任务迟到的删除响应按当前筛选刷新列表", async () => {
  const deletion = deferred<void>();
  let deletedTaskId = "";
  let deleted = false;
  deleteResponse = async (taskId) => {
    deletedTaskId = taskId;
    await deletion.promise;
    deleted = true;
  };
  const currentTasks = taskList("当前任务甲");
  currentTasks.items[0].last_run_status = "cancelled";
  listResponse = async (status) => {
    if (status === "history") return taskList(deleted ? "另一条已下线任务" : "待删除的已下线任务");
    return currentTasks;
  };
  const Page = require("@/app/(reviewer)/scheduled-tasks/page").default;
  const v = render(<Page />);
  await v.findByRole("row", { name: /当前任务甲/ });
  fireEvent.click(v.getByRole("button", { name: "查看已下线任务历史" }));
  const historicalRow = await v.findByRole("row", { name: /待删除的已下线任务/ });
  fireEvent.keyDown(within(historicalRow).getByRole("button", { name: "" }), { key: "Enter" });
  fireEvent.click(await v.findByRole("menuitem", { name: "删除" }));
  fireEvent.click(within(v.getByRole("alertdialog", { name: "确认删除" })).getByRole("button", { name: "删除" }));
  assert.equal(deletedTaskId, "待删除的已下线任务");

  fireEvent.click(v.getByRole("button", { name: "返回当前任务" }));
  await v.findByRole("row", { name: /当前任务甲/ });
  await act(async () => deletion.resolve(undefined));

  const currentRow = v.queryByRole("row", { name: /当前任务甲/ });
  assert.ok(currentRow, `当前任务行消失，请求筛选顺序：${listStatuses.join(" → ")}`);
  assert.ok(within(currentRow).getByText("未完成"));
  assert.ok(v.getByText("定时任务列表"));
  assert.ok(!v.queryByRole("row", { name: /已下线任务/ }));
  assert.deepEqual(listStatuses, ["current", "history", "current", "current"]);
});

test("过期请求失败时当前请求仍显示正在加载", async () => {
  const history = deferred<ScheduledTaskListResponse>();
  const latest = deferred<ScheduledTaskListResponse>();
  listResponse = (status) => {
    if (status === "history") return history.promise;
    return listStatuses.length === 1 ? Promise.resolve(taskList("初始任务")) : latest.promise;
  };
  const Page = require("@/app/(reviewer)/scheduled-tasks/page").default;
  const v = render(<Page />);
  await v.findByRole("button", { name: "初始任务" });
  fireEvent.click(v.getByRole("button", { name: "查看已下线任务历史" }));
  await waitFor(() => assert.equal(listStatuses.at(-1), "history"));
  fireEvent.click(v.getByRole("button", { name: "返回当前任务" }));
  await waitFor(() => assert.equal(listStatuses.at(-1), "current"));
  await act(async () => history.reject(new Error("过期请求错误")));
  assert.ok(!v.queryByText("定时任务列表加载失败"));
  assert.equal(v.getByRole("button", { name: "刷新" }).disabled, true);
  await act(async () => latest.resolve(taskList("最新任务")));
  assert.ok(v.getByRole("button", { name: "最新任务" }));
  assert.equal(v.getByRole("button", { name: "刷新" }).disabled, false);
});

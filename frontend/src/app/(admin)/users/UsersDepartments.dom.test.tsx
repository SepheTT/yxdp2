import assert from "node:assert/strict";
import { test, afterEach } from "node:test";
import React from "react";
import { mock } from "@/components/chat/entry-audit-test-support";
import type { UpdateUserPayload, UserItem } from "@/lib/api";

Object.defineProperty(globalThis, "self", { value: window, configurable: true });

const assignedId = "ada20443-f108-427f-963e-7e07857e0b02";
const unknownId = "102f80e3-4d41-4d6f-b82a-de450f40bf08";
const departments = [
  { department_id: assignedId, name: "示例部门", is_active: true },
  { department_id: "retired", name: "已归档部门", is_active: false },
];
const user = (name: string, department: string | null): UserItem => ({
  user_id: name, username: name, department, role: "viewer", access_profile: "chat_first",
  is_active: true, is_department_head: false, is_clinical_reviewer: false,
  created_at: null, display_name: null, email: null,
});
const members = [
  user("matched", assignedId),
  user("unknown", unknownId),
  user("unassigned", null),
  user("inactive", "retired"),
];
const updates: UpdateUserPayload[] = [];
let departmentFailed = false;
let departmentCalls = 0;
mock("@/components/layout/header", { Header: () => null });
mock("@/components/layout/main", { Main: ({ children }: { children: React.ReactNode }) => <main>{children}</main> });
mock("@/lib/api", {
  ...require("@/lib/api"),
  listUsers: async () => ({ items: members, total: members.length }),
  listDepartments: async (opts?: { include_inactive?: boolean }) => {
    assert.equal(opts?.include_inactive, true);
    departmentCalls++;
    if (departmentFailed) throw new Error("fixture failure");
    return departments;
  },
  updateUser: async (_id: string, payload: UpdateUserPayload) => {
    updates.push(JSON.parse(JSON.stringify(payload)));
    return members[1];
  },
});
const Page = require("./page").default;
const { cleanup, fireEvent, render, waitFor, within } = require("@testing-library/react");

afterEach(() => {
  cleanup();
  departmentFailed = false;
  departmentCalls = 0;
  updates.length = 0;
});

test("the users list resolves departments and retains an unlisted ID on unrelated edits", async () => {
  const view = render(<Page />);
  await view.findByText("示例部门");
  assert.ok(view.getByText("未设置"));
  assert.ok(view.getByText("已归档部门（已停用）"));
  assert.ok(view.getByText("部门名称未找到"));
  assert.ok(!view.container.textContent.includes(assignedId));
  assert.ok(!view.container.textContent.includes(unknownId));

  const row = view.getByRole("row", { name: /unknown/ });
  fireEvent.click(within(row).getByTitle("编辑"));
  const dialog = view.getByRole("dialog", { name: "编辑用户" });
  const form = within(dialog);
  assert.ok(form.getByText("部门名称未找到"));
  assert.ok(form.getByText(/可查看有权访问的内容/));
  assert.ok(form.getByText(/其他页面受工作模式限制/));
  fireEvent.change(form.getByLabelText("显示名"), { target: { value: "新显示名" } });
  fireEvent.click(form.getByRole("button", { name: "保存" }));
  await waitFor(() => assert.equal(updates.length, 1));
  assert.equal(updates[0].display_name, "新显示名");
  assert.ok(!("department" in updates[0]));
  assert.equal(departmentCalls, 1);
});

test("the users list shows viewer and chat-first explanations next to their badges", async () => {
  const view = render(<Page />);
  const row = within(await view.findByRole("row", { name: /matched/ }));
  for (const [badge, description] of [
    ["只读用户", "可查看有权访问的内容，不能管理用户或发布内容。"],
    ["聊天优先", "主要使用对话及其中获准的功能。其他页面受工作模式限制。"],
  ]) {
    const cell = row.getByText(badge).closest("td")!;
    assert.ok(within(cell).getByText(description), description);
  }
});

test("the department selector disables during a failed read and recovers after retry", async () => {
  departmentFailed = true;
  const view = render(<Page />);
  await view.findByRole("button", { name: "重试读取部门" });
  fireEvent.click(within(view.getByRole("row", { name: /unknown/ })).getByTitle("编辑"));
  const form = within(view.getByRole("dialog", { name: "编辑用户" }));
  assert.equal((form.getByLabelText("部门") as HTMLButtonElement).disabled, true);
  fireEvent.click(form.getByRole("button", { name: "保存" }));
  await waitFor(() => assert.equal(updates.length, 1));
  assert.ok(!("department" in updates[0]));
  departmentFailed = false;
  fireEvent.click(view.getByRole("button", { name: "重试读取部门" }));
  await view.findByText("示例部门");
  assert.equal(departmentCalls, 2);
});

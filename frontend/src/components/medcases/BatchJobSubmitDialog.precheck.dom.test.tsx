import { React, mock } from "../../../tests/entry-audit/dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

const created: Array<Record<string, unknown>> = [];
const prechecks: Array<Record<string, unknown>> = [];
let precheckMode: "blocked" | "fail" | "unread" = "blocked";
mock("next/navigation", { useRouter: () => ({ push() {}, replace() {} }) });
mock("sonner", { toast: Object.assign(() => {}, { success() {}, error() {} }) });
mock("@/lib/api", {
  listCapabilityLibrary: async () => ({ total: 1, items: [{
    skill_id: "ppi", display: { name: "住院PPI用药点评", description: "", category: "药学" },
    availability: { can_launch: true }, resolved_version_id: "v1", lifecycle: { runnable_version_label: "v1" },
  }] }),
});
mock("@/lib/hospital-api", {
  getAgentGroup: async () => ({ members: [] }),
  listAgentGroups: async () => ({ items: [], total: 0 }),
  precheckBatchJob: async (body: Record<string, unknown>) => {
    prechecks.push(body);
    if (precheckMode === "fail") throw new Error("请选择启用且包含成员的智能体组");
    if (precheckMode === "unread") return { blocked: [], unread_ids: ["m2"] };
    return { blocked: [{ medcase_id: "m1", agent_id: "ppi", agent_name: "住院PPI用药点评",
      code: "PATIENT_RECORD_SOURCE_UNSUPPORTED", message: "所选病历是早期导入的版本，这个技能读不了。" }], unread_ids: [] };
  },
  createBatchJob: async (body: Record<string, unknown>) => { created.push(body); return { id: "job-1" }; },
});

const { render, screen, fireEvent, waitFor, cleanup } = require("@testing-library/react");
const { BatchJobSubmitDialog } = require("./BatchJobSubmitDialog");
afterEach(() => { cleanup(); precheckMode = "blocked"; });

const record = (id: string, code: string) => ({
  id, mc_code: code, patient_code: code, patient_name: "合成", visit_type: 2, visit_number: "V", visit_date: "2026-10-01",
  read_state: { version_id: `ver-${id}`, encounter_id: `enc-${id}`, status: "succeeded", has_version: true, detail_count: 1, using_previous: false, job: null },
});

test("选定智能体后标出不能运行的病案，可一键去掉，提交只带能运行的病案", async () => {
  render(<BatchJobSubmitDialog open mode="agent" onOpenChange={() => {}}
    records={[record("m1", "MC03401"), record("m2", "MC03546")] as never} />);
  fireEvent.click(await screen.findByRole("radio"));
  await waitFor(() => assert.ok(screen.getByTestId("record-blocked")));
  assert.deepEqual(prechecks[0], { medcase_ids: ["m1", "m2"], agent_id: "ppi" });
  assert.match(screen.getByTestId("record-blocked").textContent || "", /「住院PPI用药点评」不能运行：所选病历是早期导入的版本/);
  assert.match(screen.getByRole("alert").textContent || "", /有 1 份病案不能由所选智能体运行/);
  fireEvent.click(screen.getByRole("button", { name: "从本次任务中去掉这些病案" }));
  await waitFor(() => assert.equal(screen.queryByTestId("record-blocked"), null));
  assert.ok(screen.getByText("MC03546"));
  assert.equal(screen.queryByText("MC03401"), null);
  assert.equal(screen.queryByText(/份病案不能由所选智能体运行/), null);
  fireEvent.click(screen.getByRole("button", { name: "提交任务" }));
  await waitFor(() => assert.equal(created.length, 1));
  assert.deepEqual(created[0].medcase_ids, ["m2"]);
});

test("运行前检查请求失败时不显示可以运行，标检查未完成并可重新检查", async () => {
  precheckMode = "fail";
  render(<BatchJobSubmitDialog open mode="agent" onOpenChange={() => {}}
    records={[record("m1", "MC03401"), record("m2", "MC03546")] as never} />);
  fireEvent.click(await screen.findByRole("radio"));
  await waitFor(() => assert.equal(screen.getAllByTestId("record-check-incomplete").length, 2));
  assert.equal(screen.queryByText("可以运行"), null);
  assert.match(screen.getByRole("alert").textContent || "", /运行前检查未完成：请选择启用且包含成员的智能体组/);
  precheckMode = "unread";
  fireEvent.click(screen.getByRole("button", { name: "重新检查" }));
  await waitFor(() => assert.equal(screen.queryAllByTestId("record-check-incomplete").length, 0));
});

test("服务端返回的未读入病案标为尚未读入，不能提交", async () => {
  precheckMode = "unread";
  render(<BatchJobSubmitDialog open mode="agent" onOpenChange={() => {}}
    records={[record("m1", "MC03401"), record("m2", "MC03546")] as never} />);
  fireEvent.click(await screen.findByRole("radio"));
  await waitFor(() => assert.ok(screen.getByText("尚未读入，请先读入并等待整理完成")));
  assert.equal(screen.getAllByText("可以运行").length, 1);
  assert.equal((screen.getByRole("button", { name: "提交任务" }) as HTMLButtonElement).disabled, true);
});

test("在提交框里去掉的病案同步通知背后列表取消勾选", async () => {
  const removedIds: string[][] = [];
  render(<BatchJobSubmitDialog open mode="agent" onOpenChange={() => {}} onRemove={(ids: string[]) => removedIds.push(ids)}
    records={[record("m1", "MC03401"), record("m2", "MC03546")] as never} />);
  fireEvent.click(await screen.findByRole("radio"));
  await waitFor(() => assert.ok(screen.getByTestId("record-blocked")));
  fireEvent.click(screen.getByRole("button", { name: "从本次任务中去掉这些病案" }));
  assert.deepEqual(removedIds, [["m1"]]);
});

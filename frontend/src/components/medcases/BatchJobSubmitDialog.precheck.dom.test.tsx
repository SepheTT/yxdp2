import { React, mock } from "../../../tests/entry-audit/dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

const created: Array<Record<string, unknown>> = [];
const prechecks: Array<Record<string, unknown>> = [];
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
    return { blocked: [{ medcase_id: "m1", agent_id: "ppi", agent_name: "住院PPI用药点评",
      code: "PATIENT_RECORD_SOURCE_UNSUPPORTED", message: "所选病历是早期导入的版本，这个技能读不了。" }], unread_ids: [] };
  },
  createBatchJob: async (body: Record<string, unknown>) => { created.push(body); return { id: "job-1" }; },
});

const { render, screen, fireEvent, waitFor, cleanup } = require("@testing-library/react");
const { BatchJobSubmitDialog } = require("./BatchJobSubmitDialog");
afterEach(cleanup);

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

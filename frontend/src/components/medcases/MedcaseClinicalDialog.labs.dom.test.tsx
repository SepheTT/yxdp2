import { React, mock } from "../../../tests/entry-audit/dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

const apiStubs = {
  listMedcaseClinicalDetails: async (_id: string, tab: string) => tab === "labs"
    ? { items: [{ detail_id: "lab-1", visit_date: "2026-10-12", fields: { name: "肌酐", result: "80" } },
      { detail_id: "lab-2", visit_date: "2026-10-12", fields: { abnormal_flag: "high" }, needs_review: true }], total: 2, empty_lab_rows: 2 }
    : { items: [], total: 0 },
  getMedcaseDetail: async () => ({ data_content: "合成原文" }),
};
mock("@/lib/api", apiStubs);
mock("@/lib/hospital-api", apiStubs);

const { render, screen, fireEvent, cleanup } = require("@testing-library/react");
const { MedcaseClinicalDialog } = require("./MedcaseClinicalDialog");
afterEach(cleanup);

test("检验页签说明有几条只有送检信息的记录未列出", async () => {
  render(<MedcaseClinicalDialog record={{ id: "synthetic", patient_name: "合成", mc_code: "SYN" } as never}
    onClose={() => {}} trigger={{ current: null }} />);
  const tab = await screen.findByRole("tab", { name: "检验" });
  fireEvent.mouseDown(tab);
  fireEvent.click(tab);
  assert.ok(await screen.findByText("肌酐"));
  assert.match(screen.getByTestId("empty-lab-rows").textContent || "", /另有 2 条检验记录只有送检信息/);
});

test("整理不出项目和结果的检验行保留并标待核对原文", async () => {
  render(<MedcaseClinicalDialog record={{ id: "synthetic", patient_name: "合成", mc_code: "SYN" } as never}
    onClose={() => {}} trigger={{ current: null }} />);
  const tab = await screen.findByRole("tab", { name: "检验" });
  fireEvent.mouseDown(tab);
  fireEvent.click(tab);
  await screen.findByText("肌酐");
  assert.equal(screen.getAllByText("未整理出，待核对原文").length, 2, "项目与结果两格");
  assert.equal(screen.getAllByRole("button", { name: "查看原文" }).length, 2);
});

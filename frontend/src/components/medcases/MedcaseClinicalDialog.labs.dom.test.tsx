import { React, mock } from "../../../tests/entry-audit/dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

const apiStubs = {
  listMedcaseClinicalDetails: async (_id: string, tab: string) => tab === "labs"
    ? { items: [{ detail_id: "lab-1", visit_date: "2026-10-12", fields: { name: "肌酐", result: "80" } }], total: 1, empty_lab_rows: 2 }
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

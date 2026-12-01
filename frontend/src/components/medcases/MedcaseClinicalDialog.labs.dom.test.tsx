import { React, mock } from "../../../tests/entry-audit/dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

const unresolved = [{ detail_id: "lab-2", visit_date: "2026-10-12", fields: {}, unresolved: true,
  preview: "标本类型：血清；检验项目：合成甲；结果：9" }];
let mainItems: unknown[] = [{ detail_id: "lab-1", visit_date: "2026-10-12", fields: { name: "肌酐", result: "80" } }];
const apiStubs = {
  listMedcaseClinicalDetails: async (_id: string, tab: string) => tab === "labs"
    ? { items: mainItems, total: mainItems.length, unresolved_items: unresolved, unresolved_total: 1 }
    : { items: [], total: 0 },
  getMedcaseDetail: async () => ({ data_content: "合成原文全文" }),
};
mock("@/lib/api", apiStubs);
mock("@/lib/hospital-api", apiStubs);

const { render, screen, fireEvent, cleanup } = require("@testing-library/react");
const { MedcaseClinicalDialog } = require("./MedcaseClinicalDialog");
afterEach(() => {
  cleanup();
  mainItems = [{ detail_id: "lab-1", visit_date: "2026-10-12", fields: { name: "肌酐", result: "80" } }];
});

async function openLabs() {
  render(<MedcaseClinicalDialog record={{ id: "synthetic", patient_name: "合成", mc_code: "SYN" } as never}
    onClose={() => {}} trigger={{ current: null }} />);
  const tab = await screen.findByRole("tab", { name: "检验" });
  fireEvent.mouseDown(tab);
  fireEvent.click(tab);
}

test("整理不出项目和结果的行放在默认折叠的分组里，点开可见内容并可看原文", async () => {
  await openLabs();
  await screen.findByText("肌酐");
  assert.equal(screen.getAllByRole("row").length, 2, "主表只有表头 + 确有结果的一行");
  const trigger = screen.getByRole("button", { name: "另有 1 条未整理出项目和结果（点开看原文）" });
  assert.equal(trigger.getAttribute("aria-expanded"), "false", "默认折叠");
  assert.equal(screen.queryByText(/合成甲/), null);
  fireEvent.click(trigger);
  assert.ok(screen.getByText("标本类型：血清；检验项目：合成甲；结果：9"), "同一行写着项目和结果时内容可见");
  const buttons = screen.getAllByRole("button", { name: "查看原文" });
  fireEvent.click(buttons[buttons.length - 1]);
  assert.ok(await screen.findByText("合成原文全文"));
  assert.equal(screen.queryByText(/只有送检信息/), null);
});

test("主表为空但有折叠行时，提示另有未整理出结果的条目而不是暂无资料", async () => {
  mainItems = [];
  await openLabs();
  assert.ok(await screen.findByText("另有 1 条未整理出结果，请看原文"));
  assert.equal(screen.queryByText("暂无符合条件的资料"), null);
});

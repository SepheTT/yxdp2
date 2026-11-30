import { React, mock } from "../../../tests/entry-audit/dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import type { MedcaseClinicalItem } from "@/lib/hospital-api";

const calls: { filter: string; page: number; groupBy?: string }[] = [];
const item = (id: string, start?: string, type = "长期"): MedcaseClinicalItem => ({
  detail_id: id, visit_date: "2026-11-30",
  fields: { name: id, order_type: type, ...(type === "临时" ? { event_time_raw: start } : { start_time: start }) },
});
const dayOne = [item("临时早", "2026-01-01 08:00", "临时"),
  ...Array.from({ length: 24 }, (_, index) => item(`长期${index}`, "2026-01-01 09:00"))];
// 院内接口已拆到 @/lib/hospital-api；两个模块用同一组替身。
const apiStubs = {
  listMedcaseClinicalDetails: async (_id: string, _tab: string, filter: string, page: number, signal?: AbortSignal, groupBy?: string) => {
    assert.ok(signal instanceof AbortSignal);
    calls.push({ filter, page, groupBy });
    if (filter === "temporary") return { items: [dayOne[0]], total: 1, total_groups: 1, page_size: 7 };
    return { items: page === 1
      ? [...Array.from({ length: 6 }, (_, index) => item(`日期${index + 2}`, `2026-01-0${index + 2}`)).reverse(), ...dayOne.slice().reverse()]
      : [item("缺日期"), item("第八天", "2026-01-08")], total: 33, total_groups: 9, page_size: 7 };
  },
  getMedcaseDetail: async () => ({ data_content: "合成原文正文" }),
};
mock("@/lib/api", apiStubs);
mock("@/lib/hospital-api", apiStubs);

const { render, screen, fireEvent, waitFor, cleanup, within } = require("@testing-library/react");
const { MedcaseClinicalDialog } = require("./MedcaseClinicalDialog");
afterEach(cleanup);

test("order dialog groups complete days, keeps source access, and resets filtered paging", async () => {
  render(<MedcaseClinicalDialog record={{ id: "synthetic", patient_name: "合成", mc_code: "SYN" } as never}
    onClose={() => {}} trigger={{ current: null }} />);
  const first = await screen.findByRole("region", { name: "2026-01-01：用药医嘱" });
  assert.equal(within(first).getAllByRole("row").length, 26);
  assert.match(within(first).getAllByRole("row")[1].textContent || "", /临时早.*临时.*2026-01-01 08:00/);
  assert.ok(within(first).getByRole("columnheader", { name: "类型" }));
  assert.ok(within(first).getAllByText("2026-01-01 09:00 ~").length);
  assert.deepEqual(screen.getAllByRole("heading", { level: 4 }).map((heading: HTMLElement) => heading.textContent),
    Array.from({ length: 7 }, (_, index) => `2026-01-0${index + 1}：用药医嘱`));
  fireEvent.click(within(first).getAllByRole("button", { name: "查看原文" })[0]);
  assert.ok(await within(first).findByText("合成原文正文"));
  fireEvent.click(screen.getByRole("button", { name: "下一页" }));
  await screen.findByRole("region", { name: "开始时间未明确：用药医嘱" });
  assert.deepEqual(screen.getAllByRole("heading", { level: 4 }).map((heading: HTMLElement) => heading.textContent),
    ["2026-01-08：用药医嘱", "开始时间未明确：用药医嘱"]);
  fireEvent.click(screen.getByRole("button", { name: "临时医嘱" }));
  await waitFor(() => assert.equal(screen.getAllByRole("row").length, 2));
  assert.deepEqual(calls, [{ filter: "all", page: 1, groupBy: "start_date" },
    { filter: "all", page: 2, groupBy: "start_date" }, { filter: "temporary", page: 1, groupBy: "start_date" }]);
});

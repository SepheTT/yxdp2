import { React, mock } from "../../../tests/entry-audit/dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";
import type { PatientRecordFact } from "@/lib/api";

let unknownTotal = false;
const calls: number[] = [];
const facts = Array.from({ length: 33 }, (_, index) => ({
  fact_id: `fact-${index}`, dimension: "medication_order", quality: "confirmed", sources: [],
  fields: { name: `合成医嘱${index}`, order_type: index % 2 ? "临时" : "长期", frequency: "每日一次",
    start_time: index === 32 ? "日期不详" : `2026-01-0${index < 25 ? 1 : index - 23} ${index % 2 ? "08:00" : "09:00"}` },
} as unknown as PatientRecordFact));
mock("@/components/pharmacist-workstation/workstation.module.css", { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) });
mock("next/link", { __esModule: true, default: ({ children, href, ...props }: any) => <a href={href} {...props}>{children}</a> });
mock("@/lib/api", {
  listPatientRecordFacts: async (_version: string, dimension: string, page: number, pageSize: number) => {
    assert.equal(dimension, "medication_order");
    assert.equal(pageSize, 200);
    assert.ok(page <= 17, "must stop after the final source page");
    calls.push(page);
    // Honour the actual server page size, including when it is below the requested size.
    return { items: facts.slice((page - 1) * 2, page * 2), total: unknownTotal ? null : facts.length, page, page_size: 2 };
  },
});

const { render, screen, fireEvent, waitFor, cleanup, within } = require("@testing-library/react");
const { RecordContent } = require("./RecordContent");
afterEach(cleanup);

for (const total of ["known", "unknown"]) test(`workstation reads orders beyond ten API pages with ${total} total`, async () => {
  unknownTotal = total === "unknown";
  calls.length = 0;
  const props = { patient: { default_readable_version_id: total, encounter_id: total } as never,
    l1: "orders", l2: "全部", refresh: 0, recordHref: "/record" };
  const view = render(<RecordContent {...props} />);
  const first = await screen.findByRole("region", { name: "2026-01-01：用药医嘱" });
  assert.ok(within(first).getAllByRole("row").length > 25);
  assert.deepEqual(calls, Array.from({ length: 17 }, (_, index) => index + 1));
  assert.ok(screen.getByText(/共 33 条/));
  assert.equal(screen.getAllByRole("heading", { level: 3 }).length, 7);
  assert.ok(within(first).getByRole("columnheader", { name: "类型" }));
  assert.ok(within(first).getAllByText("长期").length);
  assert.ok(within(first).getAllByText("临时").length);
  assert.ok(within(first).getAllByText("2026-01-01 09:00 ~").length);
  assert.ok(within(first).getAllByText("2026-01-01 08:00").length);
  assert.equal(within(first).queryByRole("columnheader", { name: "资料核对" }), null);
  assert.equal(within(first).queryByRole("link", { name: "查看合成医嘱0的病历原文" }), null);
  fireEvent.click(screen.getByRole("button", { name: "下一页资料" }));
  assert.ok(screen.getByRole("region", { name: "开始时间未明确：用药医嘱" }));
  assert.ok(screen.getByText("合成医嘱32"));
  assert.deepEqual(screen.getAllByRole("heading", { level: 3 }).map((node: HTMLElement) => node.textContent),
    ["2026-01-08：用药医嘱", "开始时间未明确：用药医嘱"]);
  view.rerender(<RecordContent {...props} l2="长期医嘱" />);
  await waitFor(() => assert.ok(screen.getByRole("region", { name: "2026-01-01：用药医嘱" })));
  // Filtering leaves five groups, so the previously last group now belongs on page one.
  assert.ok(screen.queryByText("合成医嘱32"));
  assert.equal(screen.queryByRole("button", { name: "上一页资料" }), null);
  assert.equal(screen.queryAllByText("临时").length, 0);
  assert.deepEqual(calls, Array.from({ length: 17 }, (_, index) => index + 1));
});

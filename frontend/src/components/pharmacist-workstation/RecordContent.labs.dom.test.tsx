import { React, mock } from "../../../tests/entry-audit/dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

// 院内导出里有只带送检信息的检验行：分类资料把项目和结果标成“缺”。
const facts = [
  { fact_id: "header", dimension: "lab_result", quality: "needs_review", sources: [], fields: { name: "缺", result: "缺" },
    missing_fields: { name: "missing", result: "missing", abnormal_flag: "missing", report_id: "source_unbound" } },
  // 字段没能绑定到原文、但带异常标记：不能当成只有送检信息。
  { fact_id: "unbound", dimension: "lab_result", quality: "needs_review", sources: [],
    fields: { name: "缺", result: "缺", abnormal_flag: "high" }, missing_fields: { name: "source_unbound", result: "source_unbound" } },
  { fact_id: "item", dimension: "lab_result", quality: "confirmed", sources: [],
    fields: { name: "肌酐", result: "80", unit: "μmol/L", reference_range: "57-111", report_time: "2026-10-12 11:12:22" } },
];
mock("@/components/pharmacist-workstation/workstation.module.css", { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) });
mock("next/link", { __esModule: true, default: ({ children, href, ...props }: any) => <a href={href} {...props}>{children}</a> });
mock("@/lib/api", {
  listPatientRecordFacts: async () => ({ items: facts, total: facts.length, page: 1, page_size: 200 }),
});

const { render, screen, cleanup } = require("@testing-library/react");
const { RecordContent } = require("./RecordContent");
afterEach(cleanup);

test("检验表不显示项目和结果都缺的空行，并说明未列出的条数", async () => {
  render(<RecordContent patient={{ default_readable_version_id: "v1", encounter_id: "e1" } as never}
    l1="labs" l2="全部" refresh={0} recordHref="/record" />);
  await screen.findByText("肌酐");
  const rows = screen.getAllByRole("row");
  assert.equal(rows.length, 3, "表头 + 一行检验结果 + 一行待核对");
  assert.equal(screen.queryByText("缺"), null);
  assert.ok(screen.getByText(/另有 1 条只有送检信息、没有项目和结果，未列出/));
  assert.ok(screen.getByText("待核对"));
});

test("仅异常不会因字段未绑定而说未记录异常检验结果", async () => {
  render(<RecordContent patient={{ default_readable_version_id: "v1", encounter_id: "e1" } as never}
    l1="labs" l2="仅异常" refresh={0} recordHref="/record" />);
  await screen.findByText(/未整理出项目和结果/);
  assert.equal(screen.queryByText("本版病历未记录异常检验结果。"), null);
  assert.equal(screen.queryByText("肌酐"), null);
});

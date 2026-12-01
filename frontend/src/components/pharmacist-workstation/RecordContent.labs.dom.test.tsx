import { React, mock } from "../../../tests/entry-audit/dom-setup";
import assert from "node:assert/strict";
import { afterEach, test } from "node:test";

const facts = [
  // 院内导出里只带送检信息的行：分类资料把项目和结果标成“缺”。
  { fact_id: "header", dimension: "lab_result", quality: "needs_review", sources: [], fields: { name: "缺", result: "缺" },
    missing_fields: { name: "missing", result: "missing" } },
  // closure 第 6 条：同一行写着标本、项目、结果，但没整理成字段。内容必须可见。
  { fact_id: "one-line", dimension: "lab_result", quality: "needs_review",
    sources: [{ version_id: "v1", parse_run_id: "p1", unit_id: null, page_no: null, excerpt: "标本类型：血清；检验项目：合成甲；结果：9" }],
    fields: { name: "缺", result: "缺" }, missing_fields: { name: "missing", result: "missing" } },
  // 字段没能绑定到原文、但带异常标记：同样放折叠分组，不进主表。
  { fact_id: "unbound", dimension: "lab_result", quality: "needs_review", sources: [],
    fields: { name: "缺", result: "缺", abnormal_flag: "high" }, missing_fields: { name: "source_unbound", result: "source_unbound" } },
  { fact_id: "item", dimension: "lab_result", quality: "confirmed", sources: [],
    fields: { name: "肌酐", result: "80", unit: "μmol/L", reference_range: "57-111", report_time: "2026-10-12 11:12:22" } },
];
mock("@/components/pharmacist-workstation/workstation.module.css", { __esModule: true, default: new Proxy({}, { get: (_, key) => String(key) }) });
mock("next/link", { __esModule: true, default: ({ children, href, ...props }: any) => <a href={href} {...props}>{children}</a> });
let served = facts;
let servedTotal: number | null = null;
mock("@/lib/api", {
  listPatientRecordFacts: async () => ({ items: served, total: servedTotal ?? served.length, page: 1, page_size: 200 }),
});

const { render, screen, cleanup } = require("@testing-library/react");
const { RecordContent } = require("./RecordContent");
afterEach(() => { cleanup(); served = facts; servedTotal = null; });

function show(l2: string) {
  return render(<RecordContent patient={{ default_readable_version_id: "v1", encounter_id: "e1" } as never}
    l1="labs" l2={l2} refresh={0} recordHref="/record" />);
}

test("整理不出项目和结果的行一律保留在表格下方默认折叠的分组里，逐条可看原文", async () => {
  const { container } = show("全部");
  await screen.findByText("肌酐");
  assert.equal(screen.getAllByRole("row").length, 2, "主表只有表头 + 一行确有结果的检验");
  const group = container.querySelector("details");
  assert.ok(group, "折叠分组");
  assert.equal(group.open, false, "默认折叠");
  assert.match(group.querySelector("summary").textContent, /另有 3 条未整理出项目和结果（点开看原文）/);
  assert.ok(screen.getByText("标本类型：血清；检验项目：合成甲；结果：9"), "同一行写着项目和结果时内容可见");
  assert.equal(group.querySelectorAll("li").length, 3);
  assert.equal(group.querySelectorAll('a[title="查看病历原文"]').length, 3);
  assert.equal(screen.queryByText("缺"), null);
  assert.equal(screen.queryByText(/只有送检信息/), null);
});

test("仅异常只看主表；有折叠行时不说未记录异常检验结果", async () => {
  const { container } = show("仅异常");
  await screen.findByText("另有 3 条未整理出结果，请看原文。");
  assert.equal(screen.queryByText("本版病历未记录异常检验结果。"), null);
  assert.equal(screen.queryByText("肌酐"), null);
  assert.ok(container.querySelector("details"));
});

test("没有折叠行时仅异常照常说未记录异常检验结果", async () => {
  served = [facts[3]];
  show("仅异常");
  await screen.findByText("本版病历未记录异常检验结果。");
});


test("检验很多、只载入前若干页时，仅异常不说未记录异常，并提示其余看原文", async () => {
  served = [facts[3]];
  servedTotal = 5000;
  show("仅异常");
  await screen.findAllByText(/检验共 5000 条，本页只载入前 10 条/);
  assert.equal(screen.queryByText("本版病历未记录异常检验结果。"), null);
});

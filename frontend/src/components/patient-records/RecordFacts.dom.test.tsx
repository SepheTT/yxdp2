import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type {
  PatientRecordDimension, PatientRecordFact, PatientRecordFactsSummary, PatientRecordProgress,
} from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of [
  "window", "document", "navigator", "HTMLElement", "Element", "Node",
  "MutationObserver", "Event", "MouseEvent",
]) {
  Object.defineProperty(globalThis, name, {
    value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true, React });

const keys: PatientRecordDimension[] = [
  "basic_info", "diagnosis", "medication_order", "lab_result",
  "exam_report", "vital_sign", "procedure", "billing",
];
const baseSummary: PatientRecordFactsSummary = {
  version_id: "v", parse_run_id: "r", voided: false,
  dimensions: Object.fromEntries(keys.map((key) => [key, { count: 0, needs_review: 0 }])) as PatientRecordFactsSummary["dimensions"],
  facts: { status: "published", label: "整理分类信息", completed: 5, total: 5, failed: 0 },
  has_published: true, failures: [],
};
const source = {
  source_id: "s1", version_id: "v", parse_run_id: "r", unit_id: "28:tables:0",
  page_no: 28, row_no: 2, excerpt: "血红蛋白 102", can_highlight: true,
};
function fact(dimension: PatientRecordDimension, fields: Record<string, string | null>,
  extra: Partial<PatientRecordFact> = {}): PatientRecordFact {
  return { fact_id: `${dimension}-${fields.name}`, dimension, fields, normalized: {}, quality: "confirmed",
    combination_unclear: false, sources: [source], ...extra };
}
const labFacts: PatientRecordFact[] = [
  fact("lab_result", { name: "血红蛋白", result: "102", unit: "g/L", sampling_time: "3月1日", abnormal_flag: "↓" },
    { timeline: { group_key: ["血红蛋白", "g/L"], time: "2026-03-01", unknown_time: false }, quality: "needs_review" }),
  fact("lab_result", { name: "血红蛋白", result: "10.2", unit: "g/dL", sampling_time: "3月2日", abnormal_flag: "L" },
    { timeline: { group_key: ["血红蛋白", "g/dL"], time: "2026-03-02", unknown_time: false } }),
  fact("lab_result", { name: "血红蛋白", result: "99", unit: "g/L", sampling_time: null, report_time: null },
    { timeline: { group_key: ["血红蛋白", "g/L"], time: null, unknown_time: true } }),
];

test("each classified fact with an OCR source shows its own scan hint", async () => {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  data = { basic_info: [fact("basic_info", { name: "扫描事实", value: "1" },
    { sources: [{ ...source, recognition: "ocr", scan_origin: true }] }),
    fact("basic_info", { name: "扫描文字层事实", value: "3" },
      { sources: [{ ...source, unit_id: "28:blocks:2", scan_origin: true }] }),
    fact("basic_info", { name: "电子事实", value: "2" }, { sources: [source] })] };
  currentSummary = { ...baseSummary, dimensions: { ...baseSummary.dimensions,
    basic_info: { count: 3, needs_review: 0 } } };
  render(<RecordFacts progress={progressFor("v")} hasPublished={currentSummary.has_published} versionId="v" onLocate={() => {}} onPage={() => {}} />);
  fireEvent.click(screen.getByRole("button", { name: "基本信息" }));
  await waitFor(() => assert.ok(screen.getByText("扫描事实")));
  assert.equal(screen.getAllByText("扫描识别，关键内容请看原件").length, 2);
  assert.match(screen.getByText("扫描事实").closest("tr")?.textContent ?? "", /扫描识别/);
  assert.match(screen.getByText("扫描文字层事实").closest("tr")?.textContent ?? "", /扫描识别/);
  assert.doesNotMatch(screen.getByText("电子事实").closest("tr")?.textContent ?? "", /扫描识别/);
  cleanup();
});
let currentSummary = baseSummary;
let organizeCalls = 0;
let organizeFails = false;
let structureStatus: "complete" | "failed" = "complete";
let summaryCalls = 0;
const factRequests: [PatientRecordDimension, number, number][] = [];
let batches: Record<number, PatientRecordFact[]> | undefined;
let medicationTotal: number | undefined;
let medicationReviewTotal: number | undefined;

function progressFor(version_id: string): PatientRecordProgress {
  return { version_id, facts: currentSummary.facts, updated_at: currentSummary.facts.status,
    document_structure: { status: structureStatus } } as PatientRecordProgress;
}

async function openDetails() {
  const { fireEvent, screen } = await import("@testing-library/react");
  fireEvent.click(screen.getByText("整理详情"));
}
let data: Partial<Record<PatientRecordDimension, PatientRecordFact[]>> = {};
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = {
  id: apiPath, filename: apiPath, loaded: true,
  exports: {
    organizePatientRecordNarrative: async () => {
      organizeCalls++;
      if (organizeFails) throw new Error("提交失败");
      currentSummary = { ...currentSummary, processing_mode: "full", narrative_status: "running", can_organize_narrative: false,
        facts: { ...currentSummary.facts, status: "pending" } };
      return { generation_id: "new", status: "queued" };
    },
    getPatientRecordFactsSummary: async (version_id: string) => { summaryCalls++; return { ...currentSummary, version_id }; },
    listPatientRecordFacts: async (version_id: string, dimension: PatientRecordDimension, page = 1, page_size = 200) => {
      factRequests.push([dimension, page, page_size]);
      const items = dimension === "lab_result" && batches ? batches[page] || [] : data[dimension] || [];
      const total = dimension === "lab_result" && batches ? Object.values(batches).flat().length
        : dimension === "medication_order" && medicationTotal !== undefined ? medicationTotal : items.length;
      return { version_id, items, total, page, page_size,
        needs_review_total: dimension === "medication_order" ? medicationReviewTotal : undefined };
    },
  },
} as never;

test("a member can check the recorded dose without exposing the internal detail identifier", async () => {
  const { cleanup, fireEvent, render, screen, within } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  data = {};
  currentSummary = { ...baseSummary, source_kind: "mda_medcase", narrative_status: "complete",
    medications: {
      generation_id: "generation",
      items: [], excluded_items: [], detail_decisions: [],
      coverage: { expected_detail_count: 1, base_medication_count: 1, daily_medication_count: 0 },
      unresolved_items: [{
        item_id: "order", name: "合成药品", dose: "2.5 mg", unit: null, source_role: "order", quality: "needs_review",
        issues: [], field_sources: {}, daily_expansions: [],
        sources: [{ version_id: "v", parse_run_id: "parse", generation_id: "generation",
          unit_id: null, page_no: null, detail_id: "demo-order-7", raw_only: true, citation_eligible: false }],
      }],
    } };
  try {
    render(<RecordFacts progress={progressFor("v")} hasPublished={currentSummary.has_published} versionId="v" onLocate={() => { throw Error("不可跳到空明细"); }} onPage={() => {}} />);
    await openDetails();
    const section = await screen.findByText(/用药来源与缺口/);
    fireEvent.click(section);
    const medication = within(section.closest("details")!);
    assert.ok(medication.getByText(/没有可定位的原文.*剂量：2\.5 mg/));
    assert.doesNotMatch(medication.getByText(/剂量：2\.5 mg/).textContent ?? "", /demo-order-7/);
    assert.equal(medication.queryByRole("button", { name: "原始 JSON 待核对" }), null);
  } finally {
    cleanup();
    currentSummary = baseSummary;
  }
});

test("stale facts do not use an earlier publication flag and the current maintenance notice stays readable", async () => {
  const { cleanup, render, screen } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  const old = currentSummary;
  try {
    const notice = "病历结构已更新，用药整理正在重建。本次先按病历原文查找。";
    const before = factRequests.length;
    currentSummary = { ...baseSummary, has_published: false,
      facts: { ...baseSummary.facts, status: "running", reason: "stale_structure", maintenance_status: "running", notice } };
    const props = { versionId: "v", hasPublished: true, onLocate() {}, onPage() {} };
    const view = render(<RecordFacts {...props} progress={progressFor("v")} />);
    assert.ok(screen.getByText(notice));
    assert.equal(factRequests.length, before);
    currentSummary = { ...currentSummary, facts: { ...currentSummary.facts, status: "paused",
      notice: "病历结构已更新，用药整理已暂停。你可以先查看原文或直接提问。" } };
    view.rerender(<RecordFacts {...props} progress={progressFor("v")} />);
    assert.ok(screen.getByText(/用药整理已暂停/));
  } finally { cleanup(); currentSummary = old; }
});

test("eight dimensions and a descriptive empty state use lazy organization details", async () => {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  currentSummary = { ...baseSummary, dimensions: { ...baseSummary.dimensions,
    lab_result: { count: 3, needs_review: 1 } } };
  data = { lab_result: labFacts };
  render(<RecordFacts progress={progressFor("v")} hasPublished={currentSummary.has_published} versionId="v" onLocate={() => {}} onPage={() => {}} />);
  const priorSummaries = summaryCalls;
  await screen.findByText("这份病历中暂未整理到用药记录。");
  assert.equal(summaryCalls, priorSummaries);
  assert.ok(screen.getByRole("button", { name: "检验" }));
  fireEvent.click(screen.getByRole("button", { name: "基本信息" }));
  assert.equal(screen.getByLabelText("分类维度").querySelectorAll("button").length, 8);
  await waitFor(() => assert.ok(screen.getByText("这份病历中暂未整理到基本信息记录。")));
  fireEvent.click(screen.getByRole("button", { name: "诊断" }));
  await waitFor(() => assert.ok(screen.getByText("这份病历中暂未整理到诊断记录。")));
  cleanup();
});

test("billing shows source amounts and eight navigation items without calculating totals", async () => {
  const { cleanup, fireEvent, render, screen, waitFor, within } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  currentSummary = { ...baseSummary, dimensions: { ...baseSummary.dimensions,
    billing: { count: 2, needs_review: 0 } } };
  data = { billing: [
    fact("billing", { date: "9月27日", name: "注射用青霉素", code: "Y001", quantity: "2", unit: "支", unit_price: "3.50", amount: "7.00" }),
    fact("billing", { date: "9月27日", name: "护理费", code: "N001", quantity: "1", unit: "次", unit_price: "5.00", amount: "5.00" }),
  ] };
  render(<RecordFacts progress={progressFor("v")} hasPublished={currentSummary.has_published} versionId="v" onLocate={() => {}} onPage={() => {}} />);
  assert.equal(screen.getByLabelText("分类维度").querySelectorAll("button").length, 8);
  fireEvent.click(await screen.findByRole("button", { name: "费用" }));
  await waitFor(() => assert.ok(screen.getByRole("region", { name: "费用表格" })));
  const table = within(screen.getByRole("region", { name: "费用表格" }));
  assert.deepEqual(table.getAllByRole("columnheader").map((node) => node.textContent),
    ["时间", "项目", "编码", "数量", "单价", "金额", "出处"]);
  assert.ok(table.getByText("7.00"));
  assert.equal(table.getAllByText("5.00").length, 2);
  assert.equal(screen.queryByText(/合计|总金额|12\.00/), null);
  cleanup();
});

test("lab keeps units separate, puts unknown time in its own column, and only shows source flags", async () => {
  const { cleanup, fireEvent, render, screen, waitFor, within } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  currentSummary = { ...baseSummary, dimensions: { ...baseSummary.dimensions,
    lab_result: { count: 3, needs_review: 1 } } };
  data = { lab_result: labFacts };
  render(<RecordFacts progress={progressFor("v")} hasPublished={currentSummary.has_published} versionId="v" onLocate={() => {}} onPage={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "检验" }));
  await waitFor(() => assert.equal(screen.getAllByRole("rowheader").length, 2));
  const headers = screen.getAllByRole("columnheader").map((item) => item.textContent);
  assert.deepEqual(headers, ["项目 · 单位", "3月1日", "3月2日", "时间不明"]);
  assert.ok(screen.getByText("102 g/L ↓"));
  assert.ok(screen.getByText("10.2 g/dL L"));
  assert.ok(screen.getByText("99 g/L"));
  fireEvent.change(screen.getByLabelText("按项目名筛选"), { target: { value: "不存在" } });
  assert.ok(screen.getByText("没有符合筛选条件的记录。"));
  fireEvent.change(screen.getByLabelText("按项目名筛选"), { target: { value: "血红" } });
  fireEvent.click(screen.getByLabelText("只看待核对"));
  assert.equal(within(screen.getByRole("table")).getAllByRole("rowheader").length, 1);
  assert.equal(screen.queryByText("99 g/L"), null);
  fireEvent.click(screen.getByRole("button", { name: "基本信息" }));
  fireEvent.click(screen.getByRole("button", { name: "检验" }));
  await waitFor(() => assert.ok(screen.getByText("99 g/L")));
  assert.equal((screen.getByLabelText("只看待核对") as HTMLInputElement).checked, false);
  cleanup();
});

test("medication preserves raw fields and flags unclear combinations without inferred status", async () => {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  currentSummary = { ...baseSummary, dimensions: { ...baseSummary.dimensions,
    medication_order: { count: 1, needs_review: 0 } } };
  data = { medication_order: [fact("medication_order", {
    name: "注射用哌拉西林钠", start_time: "3月1日", stop_time: null,
    dose: "2.25g", unit: null, route: "静滴", frequency: "q8h", order_type: "长期",
  }, { combination_unclear: true })] };
  render(<RecordFacts progress={progressFor("v")} hasPublished={currentSummary.has_published} versionId="v" onLocate={() => {}} onPage={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "用药" }));
  await waitFor(() => assert.ok(screen.getByText("组合关系不明确，请查看医嘱原件。")));
  assert.ok(screen.getByText("2.25g"));
  fireEvent.click(screen.getByText("明细与核对"));
  assert.ok(screen.getByText("医嘱类型：长期"));
  assert.ok(screen.getByText(/频次：/));
  assert.equal(screen.queryByText(/已执行|已停用/), null);
  cleanup();
});

test("every row can reach its exact source and expose additional page-only sources", async () => {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  currentSummary = { ...baseSummary, dimensions: { ...baseSummary.dimensions,
    diagnosis: { count: 1, needs_review: 0 } } };
  data = { diagnosis: [fact("diagnosis", { name: "疑似肺炎", code: "J18.9", category: "入院诊断", assertion: "疑似" },
    { sources: [source, { ...source, source_id: "s2", page_no: 29, can_highlight: false }] })] };
  const located: number[] = [];
  render(<RecordFacts progress={progressFor("v")} hasPublished={currentSummary.has_published} versionId="v" onLocate={(item) => { if (item.page_no !== null) located.push(item.page_no); }} onPage={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "诊断" }));
  await waitFor(() => assert.ok(screen.getByText("疑似肺炎")));
  fireEvent.click(screen.getAllByRole("button", { name: "来源文书 · 第 28 页" })[0]);
  fireEvent.click(screen.getByText("其他出处"));
  fireEvent.click(screen.getByRole("button", { name: /第 29 页 · 只能定位到页/ }));
  assert.deepEqual(located, [28, 29]);
  cleanup();
});

test("pending, failure, published gaps, and not-started states keep the original readable", async () => {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  const pages: number[] = [];
  const props = { onLocate: () => {}, onPage: (page: number) => pages.push(page) };
  data = {};
  currentSummary = { ...baseSummary, has_published: false,
    facts: { status: "running", label: "整理分类信息", completed: 2, total: 5, failed: 0 } };
  const pending = render(<RecordFacts progress={progressFor("running")} hasPublished={currentSummary.has_published} versionId="running" {...props} />);
  assert.ok(screen.getByText("正在整理资料，可先查看原文。"));
  assert.ok(screen.getByRole("button", { name: "基本信息" }));
  cleanup();
  currentSummary = { ...baseSummary, has_published: false,
    facts: { status: "failed", label: "整理分类信息", completed: 3, total: 5, failed: 1 },
    failures: [{ page_no: null, reason_code: "FAILED", message: "识别内容有误" }] };
  render(<RecordFacts progress={progressFor("failed")} hasPublished={currentSummary.has_published} versionId="failed" {...props} />);
  assert.ok(screen.getByText("资料整理未完成，可查看原文。"));
  await openDetails();
  await screen.findByText(/识别内容有误/);
  cleanup();
  currentSummary = { ...baseSummary, failures: [
    { page_no: 28, reason_code: "MODEL_DECLARED_UNREADABLE", message: "原文难以辨认，请查看原页" },
  ] };
  render(<RecordFacts progress={progressFor("gaps")} hasPublished={currentSummary.has_published} versionId="gaps" {...props} />);
  await openDetails();
  await screen.findByText(/原文难以辨认，请查看原页/);
  assert.ok(screen.getByText(/原文难以辨认，请查看原页/));
  fireEvent.click(screen.getByRole("button", { name: "查看第 28 页" }));
  assert.deepEqual(pages, [28]);
  cleanup();
  currentSummary = { ...baseSummary, has_published: false,
    facts: { status: "not_started", label: "整理分类信息", completed: 0, total: 0, failed: 0 } };
  structureStatus = "complete";
  render(<RecordFacts progress={progressFor("new")} hasPublished={currentSummary.has_published} versionId="new" {...props} />);
  await waitFor(() => assert.ok(screen.getByText("该版本尚无已整理的资料，可先查看原文。")));
  cleanup();
  structureStatus = "failed";
  render(<RecordFacts progress={progressFor("structure-failed")} hasPublished={currentSummary.has_published} versionId="structure-failed" {...props} />);
  await waitFor(() => assert.ok(screen.getByText("资料整理未完成，可查看原文。")));
  assert.equal(screen.queryByText("文书目录整理完成后会自动开始。"), null);
  cleanup();
  void pending;
});

test("paused classification without published facts says the original stays readable", async () => {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  data = {};
  structureStatus = "complete";
  currentSummary = { ...baseSummary, has_published: false,
    facts: { status: "paused", label: "整理分类信息（已暂停）", completed: 0, total: 0, failed: 0,
      notice: "分类信息整理已停用；文书目录完成后即可运行" } };
  const intervals: unknown[] = [];
  const original = window.setInterval;
  Object.defineProperty(window, "setInterval", { configurable: true, value: (...args: unknown[]) => { intervals.push(args); return 0; } });
  try {
    render(<RecordFacts progress={progressFor("paused")} hasPublished={currentSummary.has_published} versionId="paused" onLocate={() => {}} onPage={() => {}} />);
    await waitFor(() => assert.ok(screen.getByText("这份病历没有整理成用药等分类明细，可先查看原件。")));
    assert.equal(screen.queryByText("文书目录整理完成后会自动开始。"), null);
    assert.equal(intervals.length, 0);
  } finally {
    Object.defineProperty(window, "setInterval", { configurable: true, value: original });
    cleanup();
  }
});

test("HIS eight dimensions show exact detail sources, gaps and closed runtime entries", async () => {
  const { cleanup, render, screen, waitFor, fireEvent } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  const locator = { kind: "snapshot_detail" as const, version_id: "v", parse_run_id: "r", snapshot_sha256: "a".repeat(64),
    manifest_sha256: "b".repeat(64), record_document_id: "d", detail_id: "detail", unit_id: "u", segment_index: 0,
    field: "data_content" as const, start: 0, end: 3, detail_start: 2, detail_end: 5, json_pointer: null };
  const hisSource = { ...source, page_no: null, unit_id: "u", locator, document_type: "长期医嘱单" };
  data = { medication_order: [fact("medication_order", { name: "甲药" }, { sources: [hisSource] })] };
  currentSummary = { ...baseSummary, source_kind: "mda_medcase", processing_mode: "readable_only",
    medications: { generation_id: "g", items: [], excluded_items: [],
      unresolved_items: [{ item_id: "i", name: "未知药", source_role: "order", quality: "needs_review", issues: ["FIELD_MISSING:dose"],
        sources: [hisSource], field_sources: { name: [hisSource] }, daily_expansions: [] }],
      coverage: { expected_detail_count: 3, base_medication_count: 2, daily_medication_count: 1 },
      detail_decisions: [{ detail_id: "daily", role: "daily_expansion", status: "ambiguous", item_ids: [] }] } };
  const locations: unknown[] = [];
  render(<RecordFacts progress={progressFor("v")} hasPublished={currentSummary.has_published} versionId="v" onLocate={s => locations.push(s.locator)} onPage={() => assert.fail("HIS must not open page")} />);
  await openDetails();
  fireEvent.click(await screen.findByText(/用药来源与缺口/));
  assert.equal(screen.getByRole("navigation", { name: "分类维度" }).querySelectorAll("button").length, 8);
  assert.ok(screen.getByText(/未提供出院带药资料/));
  assert.ok(screen.getByText(/每日展开关联：多条基础医嘱可匹配/));
  fireEvent.click(screen.getAllByRole("button", { name: /长期医嘱单 · 第 1 段/ }).at(-1) as HTMLElement);
  assert.deepEqual(locations[0], locator);
  assert.equal(screen.queryByText(/第 28 页/), null);
  cleanup();
});


test("legacy narrative upgrade retries submission and keeps published facts while organizing", async () => {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  currentSummary = { ...baseSummary, source_kind: "mda_medcase", processing_mode: "readable_only",
    narrative_status: "not_started", can_organize_narrative: true };
  data = { basic_info: [fact("basic_info", { name: "已整理字段", value: "1" })] };
  organizeCalls = 0; organizeFails = true;
  render(<RecordFacts progress={progressFor("v")} hasPublished={currentSummary.has_published} versionId="v" onLocate={() => {}} onPage={() => {}} />);
  await openDetails();
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "整理叙述内容" })));
  fireEvent.click(screen.getByRole("button", { name: "整理叙述内容" }));
  await waitFor(() => assert.ok(screen.getByRole("alert")));
  organizeFails = false;
  fireEvent.click(screen.getByRole("button", { name: "整理叙述内容" }));
  await waitFor(() => assert.ok(screen.getByText(/正文正在整理/)));
  assert.equal(organizeCalls, 2);
  assert.equal(screen.queryByRole("button", { name: "整理叙述内容" }), null);
  fireEvent.click(screen.getByRole("button", { name: "基本信息" }));
  await waitFor(() => assert.ok(screen.getByText("已整理字段")));
  cleanup();
});

test("HIS v2 shows explicit missing fields and recorded allergen", async () => {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  currentSummary = { ...baseSummary, source_kind: "mda_medcase", coverage: { missing_sections: { weight: "missing" } }, dimensions: { ...baseSummary.dimensions, basic_info: { count: 1, needs_review: 1 } } };
  data = { basic_info: [{ ...fact("basic_info", { name: "药物过敏", value: "有" }), his_mapping: "mda-structured-facts/v2", his_metadata: { allergen: "合成药" }, missing_fields: { date: "missing" } }] };
  render(<RecordFacts progress={progressFor("v")} hasPublished={currentSummary.has_published} versionId="v" onLocate={() => {}} onPage={() => {}} />);
  fireEvent.click(screen.getByRole("button", { name: "基本信息" }));
  await screen.findByText("过敏药物：合成药");
  await openDetails();
  await screen.findByText("本次资料未找到：体重。");
  assert.equal(screen.queryByRole("columnheader", { name: "时间" }), null);
  assert.equal(screen.queryByText("缺"), null);
  cleanup();
});

test("HIS JSON-only frequency is visible as unbound, not source absence", async () => {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  currentSummary = { ...baseSummary, source_kind: "mda_medcase", dimensions: { ...baseSummary.dimensions, medication_order: { count: 1, needs_review: 1 } } };
  data = { medication_order: [{ ...fact("medication_order", { name: "合成药" }), his_mapping: "mda-structured-facts/v2", quality: "needs_review", his_metadata: { unbound_fields: { frequency: "临时" } }, missing_fields: { frequency: "source_unbound" } }] };
  render(<RecordFacts progress={progressFor("v")} hasPublished={currentSummary.has_published} versionId="v" onLocate={() => {}} onPage={() => {}} />);
  await screen.findByText("频次在原始字段有记录（临时），请核对正文。");
  assert.equal(screen.queryByText("频次：临时"), null);
  cleanup();
});

test("clinical gaps and review reasons stay visible in all three dimensions", async () => {
  const { cleanup, fireEvent, render, screen, within } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  currentSummary = baseSummary;
  data = {
    basic_info: [fact("basic_info", { name: "药物过敏", value: "有" },
      { quality: "needs_review", missing_fields: { allergen: "missing" } })],
    lab_result: [
      fact("lab_result", { name: "合成检验", result: "10" },
        { quality: "needs_review", missing_fields: { unit: "missing", sampling_time: "missing" } }),
      fact("lab_result", { name: null, result: "20" },
        { quality: "needs_review", missing_fields: { reference_range: "missing" } }),
    ],
    procedure: [fact("procedure", { name: "合成操作" },
      { quality: "needs_review", missing_fields: { incision_class: "missing", anesthesia: "missing" } })],
    medication_order: [fact("medication_order", { name: "合成用药", frequency: "长期" })],
  };
  try {
    render(<RecordFacts versionId="v" hasPublished onLocate={() => {}} onPage={() => {}} />);
    await screen.findByText("合成用药");
    assert.equal(screen.queryByText("明细与核对"), null);
    fireEvent.click(screen.getByRole("button", { name: "基本信息" }));
    await screen.findByText("原文未能确认过敏药物。");
    fireEvent.click(screen.getByRole("button", { name: "检验" }));
    await screen.findByText("原文未能确认采样时间。");
    fireEvent.click(screen.getByRole("checkbox", { name: "只看待核对" }));
    assert.ok(screen.getByText("原文未能确认单位。"));
    const unnamed = screen.getByRole("rowheader", { name: "项目待核对" }).closest("tr")!;
    assert.ok(within(unnamed).getByText("请对照原文核对。"));
    fireEvent.change(screen.getByLabelText("按项目名筛选"), { target: { value: "合成检验" } });
    assert.equal(screen.queryByRole("rowheader", { name: "项目待核对" }), null);
    fireEvent.click(screen.getByRole("button", { name: "手术／操作" }));
    await screen.findByText("原文未能确认切口类别。");
    assert.ok(screen.getByText("原文未能确认麻醉方式。"));
  } finally { cleanup(); data = {}; }
});

test("all medications share one review instruction and OCR headings have small readable labels", async () => {
  const { cleanup, fireEvent, render, screen } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  const ocr = "# 第 13 页\n# 医师签名：\n药品编号 #123";
  data = {
    basic_info: [fact("basic_info", { name: "病程", value: ocr })],
    medication_order: ["合成医嘱甲", "合成医嘱乙"].map(name =>
      fact("medication_order", { name }, { quality: "needs_review" })),
  };
  currentSummary = baseSummary;
  try {
    render(<RecordFacts versionId="v" hasPublished onLocate={() => {}} onPage={() => {}} />);
    await screen.findByText("合成医嘱甲");
    assert.equal(screen.queryByText("待核对", { exact: true }), null);
    assert.equal(screen.getAllByText(/这份病历的医嘱均需核对，请点出处对照原文。/).length, 1);
    fireEvent.click(screen.getByRole("button", { name: "基本信息" }));
    assert.ok(await screen.findByRole("heading", { level: 5, name: "第 13 页" }));
    assert.ok(screen.getByRole("heading", { level: 5, name: "医师签名：" }));
    assert.ok(screen.getByText("药品编号 #123"));
    assert.equal(screen.queryByText(/^# /), null);
  } finally { cleanup(); data = {}; }
});

test("medication dose units use one marker per row and one explanation", async () => {
  const { cleanup, render, screen, within } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  data = { medication_order: [
    fact("medication_order", { name: "甲医嘱", dose: "0.2" }, { quality: "needs_review", missing_fields: { unit: "missing" } }),
    fact("medication_order", { name: "乙医嘱", dose: "0.5" }, { quality: "needs_review", missing_fields: { unit: "missing", route: "source_conflict" } }),
    fact("medication_order", { name: "丙医嘱", dose: "1", unit: "mg" }),
    fact("medication_order", { name: "丁医嘱", dose: "2" }, { quality: "needs_review", missing_fields: { unit: "source_unbound" } }),
    fact("medication_order", { name: "戊医嘱", dose: "0.1" }, { quality: "needs_review" }),
  ] };
  currentSummary = baseSummary;
  try {
    render(<RecordFacts versionId="v" hasPublished onLocate={() => {}} onPage={() => {}} />);
    await screen.findByText("甲医嘱");
    assert.ok(screen.getByRole("columnheader", { name: "剂量" }));
    assert.equal(screen.queryByRole("columnheader", { name: /含单位/ }), null);
    const row = (name: string) => within(screen.getByText(name).closest("tr")!);
    assert.equal(screen.getAllByText(/带“单位待核”的剂量在原文中未能确认单位/).length, 1);
    assert.equal(screen.queryByText("原文未能确认单位。"), null);
    assert.equal(row("甲医嘱").getAllByText("单位待核").length, 1);
    assert.equal(row("甲医嘱").queryByText("待核对", { exact: true }), null);
    assert.ok(row("乙医嘱").getByText("途径与正文冲突，请对照原文。"));
    assert.ok(row("丙医嘱").getByText("1 mg"));
    assert.equal(row("丙医嘱").queryByText("单位待核"), null);
    assert.ok(row("丁医嘱").getByText("单位在原始字段有记录，请核对正文。"));
    assert.equal(row("戊医嘱").getAllByText("单位待核").length, 1);
    assert.equal(row("戊医嘱").queryByText("待核对", { exact: true }), null);
  } finally { cleanup(); data = {}; }
});

test("mixed medication review marks only the items to check", async () => {
  const { cleanup, render, screen, within } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  data = { medication_order: [
    fact("medication_order", { name: "合成医嘱甲" }, { quality: "needs_review" }),
    fact("medication_order", { name: "合成医嘱乙" }),
  ] };
  currentSummary = baseSummary;
  try {
    render(<RecordFacts versionId="v" hasPublished onLocate={() => {}} onPage={() => {}} />);
    const row = (await screen.findByText("合成医嘱甲")).closest("tr")!;
    assert.ok(within(row).getByText("待核对", { exact: true }));
    assert.equal(screen.getAllByText("待核对", { exact: true }).length, 1);
    assert.equal(screen.queryByText(/这份病历的医嘱均需核对/), null);
  } finally { cleanup(); data = {}; }
});

test("a page of medication warnings uses the count for the whole record", async () => {
  const { cleanup, render, screen } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  data = { medication_order: [fact("medication_order", { name: "合成医嘱" }, { quality: "needs_review" })] };
  medicationTotal = 21;
  currentSummary = baseSummary;
  try {
    for (const reviewed of [21, 20]) {
      medicationReviewTotal = reviewed;
      render(<RecordFacts versionId="v" hasPublished onLocate={() => {}} onPage={() => {}} />);
      await screen.findByText("合成医嘱");
      assert.equal(Boolean(screen.queryByText(/这份病历的医嘱均需核对/)), reviewed === 21);
      assert.equal(Boolean(screen.queryByText("待核对", { exact: true })), reviewed === 20);
      cleanup();
    }
  } finally {
    cleanup(); data = {}; medicationTotal = undefined; medicationReviewTotal = undefined;
  }
});

test("switching versions discards the old organization details and requires a new read", async () => {
  const { cleanup, render, screen } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  currentSummary = { ...baseSummary, narrative_status: "partial", can_organize_narrative: true,
    coverage: { missing_sections: { allergy: "missing" } },
    medications: { generation_id: "old", items: [], unresolved_items: [], excluded_items: [],
      coverage: { expected_detail_count: 7, base_medication_count: 0, daily_medication_count: 0 }, detail_decisions: [] } };
  const props = { onLocate() {}, onPage() {} };
  try {
    const view = render(<RecordFacts {...props} versionId="v" />);
    await openDetails();
    await screen.findByRole("button", { name: "重试整理叙述内容" });
    assert.ok(screen.getByText("本次资料未找到：过敏。"));
    assert.ok(screen.getByText(/^用药来源与缺口/));
    const before = summaryCalls;
    currentSummary = { ...baseSummary, coverage: { missing_sections: { weight: "missing" } } };
    view.rerender(<RecordFacts {...props} versionId="v2" />);
    assert.equal(screen.queryByRole("button", { name: "重试整理叙述内容" }), null);
    assert.equal(screen.queryByText("本次资料未找到：过敏。"), null);
    assert.equal(screen.queryByText(/^用药来源与缺口/), null);
    assert.equal(summaryCalls, before);
    await openDetails();
    await screen.findByText("本次资料未找到：体重。");
    assert.equal(summaryCalls, before + 1);
    assert.equal(screen.queryByText("部分正文未能整理，可查看原文核对。"), null);
  } finally { cleanup(); currentSummary = baseSummary; }
});

test("published generations refresh the selected facts and translate hospital section names", async () => {
  const { cleanup, fireEvent, render, screen } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  const section = fact("basic_info", { name: "入院记录 · CHIEF_COMPLAINT", value: "合成主诉" },
    { his_metadata: { narrative_only: true } });
  data = { basic_info: [section] };
  currentSummary = baseSummary;
  const props = { versionId: "v", hasPublished: true, onLocate() {}, onPage() {} };
  const view = render(<RecordFacts {...props} progress={progressFor("v")} />);
  fireEvent.click(screen.getByRole("button", { name: "基本信息" }));
  await screen.findByText("主诉");
  assert.equal(screen.queryByText(/CHIEF_COMPLAINT/), null);
  data = { basic_info: [section, fact("basic_info", { name: "入院记录 · PERSONAL_HISTORY", value: "合成个人史" })] };
  view.rerender(<RecordFacts {...props} progress={{ ...progressFor("v"), updated_at: "new-publication" }} />);
  await screen.findByText("个人史");
  cleanup();
});

test("first medication page is bounded; the lab table reads all pages including a later time point", async () => {
  const { cleanup, fireEvent, render, screen, within } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  currentSummary = baseSummary;
  data = { medication_order: [fact("medication_order", { name: "示例药", dose: "2", unit: "mg" })] };
  medicationTotal = 21;
  batches = { 1: labFacts.slice(0, 1), 2: labFacts.slice(1) };
  const start = factRequests.length;
  try {
    render(<RecordFacts versionId="v" hasPublished onLocate={() => {}} onPage={() => {}} />);
    await screen.findByText("示例药");
    assert.deepEqual(factRequests.slice(start), [["medication_order", 1, 20]]);
    fireEvent.click(screen.getByRole("button", { name: "下一页" }));
    await screen.findByText("示例药");
    assert.deepEqual(factRequests.at(-1), ["medication_order", 2, 20]);
    fireEvent.click(screen.getByRole("button", { name: "检验" }));
    await screen.findByRole("columnheader", { name: "时间不明" });
    assert.equal(within(screen.getByRole("table")).getAllByRole("rowheader").length, 2);
    assert.deepEqual(factRequests.slice(-2), [["lab_result", 1, 200], ["lab_result", 2, 200]]);
  } finally { cleanup(); batches = undefined; medicationTotal = undefined; }
});

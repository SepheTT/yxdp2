import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type {
  PatientRecordDimension, PatientRecordFact, PatientRecordFactsSummary,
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
  const { cleanup, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  data = { basic_info: [fact("basic_info", { name: "扫描事实", value: "1" },
    { sources: [{ ...source, recognition: "ocr", scan_origin: true }] }),
    fact("basic_info", { name: "扫描文字层事实", value: "3" },
      { sources: [{ ...source, unit_id: "28:blocks:2", scan_origin: true }] }),
    fact("basic_info", { name: "电子事实", value: "2" }, { sources: [source] })] };
  currentSummary = { ...baseSummary, dimensions: { ...baseSummary.dimensions,
    basic_info: { count: 3, needs_review: 0 } } };
  render(<RecordFacts versionId="v" onLocate={() => {}} onPage={() => {}} />);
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
    getPatientRecordFactsSummary: async () => currentSummary,
    getPatientRecordProgress: async () => ({ document_structure: { status: structureStatus } }),
    listPatientRecordFacts: async (_version: string, dimension: PatientRecordDimension) => ({
      items: data[dimension] || [], total: (data[dimension] || []).length, page: 1, page_size: 200,
    }),
  },
} as never;

test("a member can check the structured-only dose against the medication detail identifier", async () => {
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
    render(<RecordFacts versionId="v" onLocate={() => { throw Error("不可跳到空明细"); }} onPage={() => {}} />);
    const section = await screen.findByText(/完整用药来源与缺口/);
    fireEvent.click(section);
    const medication = within(section.closest("details")!);
    assert.ok(medication.getByText(/医嘱明细.*demo-order-7.*剂量：2\.5 mg/));
    assert.equal(medication.queryByRole("button", { name: "原始 JSON 待核对" }), null);
  } finally {
    cleanup();
    currentSummary = baseSummary;
  }
});

test("stale facts remove old classifications and poll the maintenance receipt", async () => {
  const { act, cleanup, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  let tick: (() => void) | null = null;
  const originalSet = window.setInterval, originalClear = window.clearInterval;
  window.setInterval = ((callback: () => void) => { tick = callback; return 1; }) as typeof window.setInterval;
  window.clearInterval = (() => { tick = null; }) as typeof window.clearInterval;
  try {
    const notice = "病历结构已更新，用药整理正在重建。本次先按病历原文查找。";
    data = { basic_info: [fact("basic_info", { name: "旧分类", value: "旧值" })] };
    currentSummary = { ...baseSummary, has_published: false,
      facts: { ...baseSummary.facts, status: "running", reason: "stale_structure", maintenance_status: "running", notice } };
    render(<RecordFacts versionId="v" onLocate={() => {}} onPage={() => {}} />);
    await waitFor(() => assert.ok(screen.getByText(notice)));
    assert.ok(tick); assert.equal(screen.queryByText("旧分类"), null);
    assert.equal(screen.queryByText(/暂未整理到基本信息/), null);
    currentSummary = { ...currentSummary, facts: { ...currentSummary.facts, status: "paused", maintenance_status: "cancelled",
      notice: "病历结构已更新，用药整理已暂停。你可以先查看原文或直接提问。" } };
    await act(async () => { tick?.(); });
    await waitFor(() => assert.ok(screen.getByText(/用药整理已暂停/)));
    assert.equal(tick, null);
  } finally { cleanup(); window.setInterval = originalSet; window.clearInterval = originalClear; currentSummary = baseSummary; }
});

test("eight dimension counts and a descriptive empty state", async () => {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  currentSummary = { ...baseSummary, dimensions: { ...baseSummary.dimensions,
    lab_result: { count: 3, needs_review: 1 } } };
  data = { lab_result: labFacts };
  render(<RecordFacts versionId="v" onLocate={() => {}} onPage={() => {}} />);
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "检验 3 · 1 待核对" })));
  assert.equal(screen.getByLabelText("分类维度").querySelectorAll("button").length, 8);
  await waitFor(() => assert.ok(screen.getByText("这份病历中暂未整理到基本信息记录。")));
  fireEvent.click(screen.getByRole("button", { name: "诊断 0" }));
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
  render(<RecordFacts versionId="v" onLocate={() => {}} onPage={() => {}} />);
  assert.equal(screen.getByLabelText("分类维度").querySelectorAll("button").length, 8);
  fireEvent.click(await screen.findByRole("button", { name: "费用 2" }));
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
  render(<RecordFacts versionId="v" onLocate={() => {}} onPage={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "检验 3 · 1 待核对" }));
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
  fireEvent.click(screen.getByRole("button", { name: "基本信息 0" }));
  fireEvent.click(screen.getByRole("button", { name: "检验 3 · 1 待核对" }));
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
  render(<RecordFacts versionId="v" onLocate={() => {}} onPage={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "医嘱／用药 1" }));
  await waitFor(() => assert.ok(screen.getByText("⚠ 组合关系不明确，请查看医嘱原件。")));
  assert.ok(screen.getByText("2.25g"));
  assert.ok(screen.getByText("长期"));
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
  render(<RecordFacts versionId="v" onLocate={(item) => { if (item.page_no !== null) located.push(item.page_no); }} onPage={() => {}} />);
  fireEvent.click(await screen.findByRole("button", { name: "诊断 1" }));
  await waitFor(() => assert.ok(screen.getByText("疑似肺炎")));
  fireEvent.click(screen.getAllByRole("button", { name: "第 28 页" })[0]);
  fireEvent.click(screen.getByText("查看全部 2 处来源"));
  fireEvent.click(screen.getByRole("button", { name: "第 29 页 · 只能定位到页" }));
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
  const pending = render(<RecordFacts versionId="running" {...props} />);
  await waitFor(() => assert.ok(screen.getByText("正在整理分类信息：已完成 2 / 5 项。")));
  assert.ok(screen.getByRole("button", { name: "基本信息 —" }));
  cleanup();
  currentSummary = { ...baseSummary, has_published: false,
    facts: { status: "failed", label: "整理分类信息", completed: 3, total: 5, failed: 1 },
    failures: [{ page_no: null, reason_code: "FAILED", message: "识别内容有误" }] };
  render(<RecordFacts versionId="failed" {...props} />);
  await waitFor(() => assert.ok(screen.getByText(/分类信息整理未完成：识别内容有误。原文仍然可以查阅。/)));
  cleanup();
  currentSummary = { ...baseSummary, failures: [
    { page_no: 28, reason_code: "MODEL_DECLARED_UNREADABLE", message: "原文难以辨认，请查看原页" },
  ] };
  render(<RecordFacts versionId="gaps" {...props} />);
  await waitFor(() => assert.ok(screen.getByText(/以下 1 处内容未能整理/)));
  fireEvent.click(screen.getByText(/以下 1 处内容未能整理/));
  assert.ok(screen.getByText(/原文难以辨认，请查看原页/));
  fireEvent.click(screen.getByRole("button", { name: "第 28 页" }));
  assert.deepEqual(pages, [28]);
  cleanup();
  currentSummary = { ...baseSummary, has_published: false,
    facts: { status: "not_started", label: "整理分类信息", completed: 0, total: 0, failed: 0 } };
  structureStatus = "complete";
  render(<RecordFacts versionId="new" {...props} />);
  await waitFor(() => assert.ok(screen.getByText("文书目录整理完成后会自动开始。")));
  cleanup();
  structureStatus = "failed";
  render(<RecordFacts versionId="structure-failed" {...props} />);
  await waitFor(() => assert.ok(screen.getByText("文书目录整理失败，分类信息无法生成。原文仍然可以查阅。")));
  assert.equal(screen.queryByText("文书目录整理完成后会自动开始。"), null);
  cleanup();
  void pending;
});

test("paused classification without published facts says the original stays readable", async () => {
  const { cleanup, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  data = {};
  structureStatus = "complete";
  currentSummary = { ...baseSummary, has_published: false,
    facts: { status: "paused", label: "整理分类信息（已暂停）", completed: 0, total: 0, failed: 0 } };
  const intervals: unknown[] = [];
  const original = window.setInterval;
  Object.defineProperty(window, "setInterval", { configurable: true, value: (...args: unknown[]) => { intervals.push(args); return 0; } });
  try {
    render(<RecordFacts versionId="paused" onLocate={() => {}} onPage={() => {}} />);
    await waitFor(() => assert.ok(screen.getByText("分类信息整理已停用；文书目录完成后即可运行，原文仍可查阅")));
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
  render(<RecordFacts versionId="v" onLocate={s => locations.push(s.locator)} onPage={() => assert.fail("HIS must not open page")} />);
  await waitFor(() => assert.ok(screen.getByText(/完整用药来源与缺口/)));
  assert.equal(screen.getByRole("navigation", { name: "分类维度" }).querySelectorAll("button").length, 8);
  assert.ok(screen.getByText(/叙述内容：等待后台补充/));
  assert.ok(screen.getByText(/未提供出院带药资料/));
  assert.ok(screen.getByText(/每日展开关联：多条基础医嘱可匹配/));
  fireEvent.click(screen.getAllByText(/长期医嘱单 · 明细/)[0]);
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
  render(<RecordFacts versionId="v" onLocate={() => {}} onPage={() => {}} />);
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "整理叙述内容" })));
  fireEvent.click(screen.getByRole("button", { name: "整理叙述内容" }));
  await waitFor(() => assert.ok(screen.getByRole("alert")));
  organizeFails = false;
  fireEvent.click(screen.getByRole("button", { name: "整理叙述内容" }));
  await waitFor(() => assert.ok(screen.getByText(/叙述内容：后台补充中/)));
  assert.equal(organizeCalls, 2);
  assert.equal(screen.queryByRole("button", { name: "整理叙述内容" }), null);
  await waitFor(() => assert.ok(screen.getByText("已整理字段")));
  cleanup();
});

test("HIS v2 shows explicit missing fields and recorded allergen", async () => {
  const { cleanup, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  currentSummary = { ...baseSummary, source_kind: "mda_medcase", coverage: { missing_sections: { weight: "missing" } }, dimensions: { ...baseSummary.dimensions, basic_info: { count: 1, needs_review: 1 } } };
  data = { basic_info: [{ ...fact("basic_info", { name: "药物过敏", value: "有" }), his_mapping: "mda-structured-facts/v2", his_metadata: { allergen: "合成药" }, missing_fields: { date: "missing" } }] };
  render(<RecordFacts versionId="v" onLocate={() => {}} onPage={() => {}} />);
  await waitFor(() => assert.ok(screen.getByText("过敏药物：合成药")));
  assert.ok(screen.getByText("体重：缺"));
  assert.ok(screen.getByText("日期：缺"));
  assert.ok(screen.getByText("缺"));
  cleanup();
});

test("HIS JSON-only frequency is visible as unbound, not source absence", async () => {
  const { cleanup, fireEvent, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  currentSummary = { ...baseSummary, source_kind: "mda_medcase", dimensions: { ...baseSummary.dimensions, medication_order: { count: 1, needs_review: 1 } } };
  data = { medication_order: [{ ...fact("medication_order", { name: "合成药" }), his_mapping: "mda-structured-facts/v2", quality: "needs_review", his_metadata: { unbound_fields: { frequency: "临时" } }, missing_fields: { frequency: "source_unbound" } }] };
  render(<RecordFacts versionId="v" onLocate={() => {}} onPage={() => {}} />);
  await waitFor(() => assert.ok(screen.getByRole("button", { name: /医嘱／用药/ })));
  fireEvent.click(screen.getByRole("button", { name: /医嘱／用药/ }));
  await waitFor(() => assert.ok(screen.getByText("原始字段（待核对）：频次 临时")));
  assert.ok(screen.getByText("频次：待核对（原始字段有值）"));
  cleanup();
});

test("HIS facts distinguish structured fields, model extraction and original prose and refresh after supplementation", async () => {
  const { cleanup, render, screen, waitFor } = await import("@testing-library/react");
  const { RecordFacts } = await import("./RecordFacts");
  structureStatus = "complete";
  const locator = { kind: "snapshot_detail" as const, version_id: "v", parse_run_id: "r", snapshot_sha256: "a".repeat(64),
    manifest_sha256: "b".repeat(64), record_document_id: "d", detail_id: "detail", unit_id: "u", segment_index: 0,
    field: "data_content" as const, start: 0, end: 3, detail_start: 2, detail_end: 5, json_pointer: null };
  const hisSource = { ...source, page_no: null, locator, source_role: "structured_record" };
  const structured = fact("basic_info", { name: "结构化年龄", value: "45" }, { sources: [hisSource] });
  data = { basic_info: [structured] };
  currentSummary = { ...baseSummary, source_kind: "mda_medcase", narrative_status: "not_started",
    dimensions: { ...baseSummary.dimensions, basic_info: { count: 1, needs_review: 0 } } };
  render(<RecordFacts versionId="v" onLocate={() => {}} onPage={() => {}} />);
  await waitFor(() => assert.ok(screen.getByText("结构化字段")));
  data = { basic_info: [structured,
    fact("basic_info", { name: "补充年龄", value: "45" }, { sources: [{ ...hisSource, extraction_method: "narrative_model" }] }),
    fact("basic_info", { name: "入院原文", value: "合成文本" }, { sources: [{ ...hisSource, source_role: "narrative_mention" }], his_metadata: { narrative_only: true } })] };
  currentSummary = { ...currentSummary, narrative_status: "complete",
    dimensions: { ...currentSummary.dimensions, basic_info: { count: 3, needs_review: 0 } } };
  await waitFor(() => assert.ok(screen.getByText("补充年龄")), { timeout: 5000 });
  assert.ok(screen.getByText("文书提取"));
  assert.ok(screen.getByText("原文片段"));
  assert.ok(screen.getByText("结构化字段"));
  cleanup();
});

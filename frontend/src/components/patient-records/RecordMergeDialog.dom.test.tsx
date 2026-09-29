import assert from "node:assert/strict";
import { test } from "node:test";
import React from "react";
import { JSDOM } from "jsdom";
import type { PatientRecordEncounter, PatientRecordMergeCandidate } from "@/lib/api";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const name of ["window", "document", "navigator", "HTMLElement", "Element", "Node",
  "MutationObserver", "Event", "CustomEvent", "DocumentFragment", "NodeFilter", "HTMLInputElement"]) {
  Object.defineProperty(globalThis, name, {
    value: name === "window" ? dom.window : (dom.window as unknown as Record<string, unknown>)[name],
    configurable: true,
  });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.assign(globalThis, { getComputedStyle: dom.window.getComputedStyle.bind(dom.window) });

const source: PatientRecordEncounter = {
  encounter_id: "source", uploaded_by: "member", hospital: "医院甲", source: null,
  display_summary: "张某", encounter_time: null, created_at: "2026-09-26", revision: 1,
  identifier_summary: [
    { identifier_type: "medical_record_no", raw_value: "12345" },
    { identifier_type: "admission_count", raw_value: "2" },
    { identifier_type: "admission_date", raw_value: "2026-09-20" },
  ],
  latest_active_version_id: "v1", default_readable_version_id: "v1",
  version_count: 2, active_version_count: 2, voided_version_count: 0, voided: false,
};
const target: PatientRecordEncounter = {
  ...source, encounter_id: "target", display_summary: "张某（已有）", revision: 3, version_count: 3,
};
const candidate: PatientRecordMergeCandidate = {
  encounter_id: "target", revision: 3, source_revision: 1, can_merge: true,
  hospital: "医院甲", source: null, display_summary: "张某（已有）", conflicts: [],
  evidence: [{ source_version_id: "v1", target_version_id: "v2",
    namespace: "hospital", matched_by: "medical_record_no+admission_count" }],
};
let mode: "empty" | "hints" | "unestablished" | "candidate" | "unconfirmed" | "date" | "both"
  | "duplicates" | "mixed" | "sparse" | "aggregate" | "aggregateDisjoint" = "empty";
let changed = false;
let mergeCalls = 0;
const apiPath = require.resolve("@/lib/api");
require.cache[apiPath] = {
  id: apiPath, filename: apiPath, loaded: true,
  exports: {
    listPatientRecordEncounterVersions: async (id: string) => ({ items:
      (id === "source" ? [1, 2] : [1, 2, 3]).map((number) => ({
        version_id: `${id}-${number}`, encounter_id: id, uploaded_by: "member",
        upload_sequence: number, original_name: "record.pdf", file_size_bytes: 1,
        created_at: "2026-09-26", status: "active", revision: 1, processing_status: "success",
      })), total: id === "source" ? 2 : 3 }),
    getPatientRecordEncounter: async (id: string) => id === "source"
      ? { ...source, hospital_values: ["医院甲"],
        source_values: mode === "aggregate" || mode === "aggregateDisjoint" ? ["来源甲"] : [],
        source: mode === "aggregate" || mode === "aggregateDisjoint" ? "来源甲" : source.source,
        revision: changed ? 2 : 1 }
      : { ...target, hospital: mode === "unconfirmed" || mode === "both" || mode === "sparse" || mode === "hints"
          || mode === "aggregate" || mode === "aggregateDisjoint"
          ? null : target.hospital,
        source: mode === "sparse" ? "来源乙" : target.source,
        hospital_values: mode === "aggregate" ? ["医院乙", "医院甲"]
          : mode === "aggregateDisjoint" ? ["医院乙"]
            : mode === "unconfirmed" || mode === "both" || mode === "sparse" || mode === "hints" ? [] : ["医院甲"],
        source_values: mode === "aggregate" ? ["来源乙", "来源甲"]
          : mode === "aggregateDisjoint" || mode === "sparse" ? ["来源乙"] : [],
        revision: changed ? 4 : 3,
        identifier_summary: mode === "duplicates"
          ? [...target.identifier_summary, ...target.identifier_summary,
            { identifier_type: "inpatient_no", raw_value: "A1" },
            { identifier_type: "inpatient_no", raw_value: "A1" },
            { identifier_type: "inpatient_no", raw_value: "B2" }]
          : mode === "mixed" ? [...target.identifier_summary,
            { identifier_type: "admission_count", raw_value: "3" }]
          : mode === "sparse" ? [] : mode === "date" || mode === "both"
            ? target.identifier_summary.filter((item) => item.identifier_type !== "admission_count")
            : mode === "hints"
            ? [{ identifier_type: "medical_record_no", raw_value: "12345" },
              { identifier_type: "admission_count", raw_value: "3" },
              { identifier_type: "admission_date", raw_value: "2026-09-21" }]
          : changed
          ? [{ identifier_type: "medical_record_no", raw_value: "12345" },
            { identifier_type: "admission_count", raw_value: "2" },
            { identifier_type: "admission_date", raw_value: "2026-09-21" }]
          : target.identifier_summary },
    getPatientRecordMergeCandidates: async () => mode === "empty"
      ? { items: [], hints: [] }
      : mode === "hints" || mode === "unestablished"
        ? { items: [], hints: [{ ...candidate, can_merge: false,
          conflicts: mode === "hints" ? ["admission_count", "admission_date"]
            : ["admission_not_established"],
          warnings: mode === "hints" ? ["hospital_unconfirmed"] : [],
          evidence: [{ ...candidate.evidence[0], matched_by: null }] }] }
        : { items: [{ ...candidate, warnings: mode === "both" ? ["hospital_unconfirmed", "admission_count_missing"]
          : mode === "unconfirmed" ? ["hospital_unconfirmed"]
          : mode === "date" ? ["admission_count_missing"] : [],
          revision: changed ? 4 : 3,
          source_revision: changed ? 2 : 1 }], hints: [] },
    mergePatientRecordEncounters: async () => {
      mergeCalls++;
      changed = true;
      throw { status: 409, detail: "REVISION_CONFLICT" };
    },
  },
} as never;

test("merge dialog handles empty and non-selectable conflict hints", async () => {
  const { render, screen, cleanup, waitFor } = await import("@testing-library/react");
  const { RecordMergeDialog } = await import("./RecordMergeDialog");
  mode = "empty";
  render(<RecordMergeDialog open onOpenChange={() => {}} source={source}
    onMerged={() => {}} onResolved={() => {}} />);
  await waitFor(() => assert.ok(screen.getByText("没有找到可能是同一次就诊的其他记录")));
  assert.equal(screen.queryAllByRole("radio").length, 0);
  cleanup();

  mode = "hints";
  changed = false;
  render(<RecordMergeDialog open onOpenChange={() => {}} source={source}
    onMerged={() => {}} onResolved={() => {}} />);
  await waitFor(() => assert.ok(screen.getByText(/住院次数不同：请对照原件核对住院次数/)));
  assert.ok(screen.getByText(/医院未确认：已有记录没有记录医院，请对照原件核对/));
  assert.ok(screen.getByText(/入院日期不同：请对照原件核对入院日期/));
  assert.ok(screen.getByText("以下记录的信息有冲突，当前不能合并"));
  assert.equal(screen.queryAllByRole("radio").length, 0);
  assert.equal(screen.getByRole("button", { name: "确认选择" }).hasAttribute("disabled"), true);
  cleanup();

  mode = "unestablished";
  render(<RecordMergeDialog open onOpenChange={() => {}} source={source}
    onMerged={() => {}} onResolved={() => {}} />);
  await waitFor(() => assert.ok(screen.getByText(
    /尚不能确认是同一次住院：请对照原件核对住院次数和住院号/)));
  cleanup();
});

test("merge choices start empty and conflict reload preserves choice with updated comparison", async () => {
  const { render, screen, fireEvent, cleanup, waitFor } = await import("@testing-library/react");
  const { RecordMergeDialog } = await import("./RecordMergeDialog");
  mode = "candidate";
  changed = false;
  mergeCalls = 0;
  render(<RecordMergeDialog open onOpenChange={() => {}} source={source}
    onMerged={() => {}} onResolved={() => {}} />);
  await waitFor(() => assert.ok(screen.getByRole("button", { name: /病案号 12345/ })));
  fireEvent.click(screen.getByRole("button", { name: /病案号 12345/ }));
  assert.equal(screen.getAllByRole("radio").length, 3);
  assert.equal(screen.getAllByRole<HTMLInputElement>("radio").some((item) => item.checked), false);
  assert.ok(screen.getByText(/当前记录的 2 个上传版本和右侧的/));
  assert.ok(screen.getByText(/当前记录保留：第 1 版、第 2 版/));
  assert.ok(screen.getByText(/已有记录保留：第 1 版、第 2 版、第 3 版/));
  fireEvent.click(screen.getByLabelText("是同一次，合并到已有记录"));
  fireEvent.change(screen.getByPlaceholderText("写下核对了哪些号码或原件内容"),
    { target: { value: "核对病案号和住院次数" } });
  fireEvent.click(screen.getByRole("button", { name: "确认选择" }));
  await waitFor(() => assert.ok(screen.getByText(/内容已被更新/)));
  assert.equal(mergeCalls, 1);
  assert.equal(screen.getByLabelText<HTMLInputElement>("是同一次，合并到已有记录").checked, true);
  assert.ok(screen.getByDisplayValue("核对病案号和住院次数"));
  assert.ok(screen.getByText("2026-09-21"));
  cleanup();
});

test("hospital-unconfirmed merge candidate is selectable and requires an explicit choice", async () => {
  const { render, screen, fireEvent, cleanup, waitFor, within } = await import("@testing-library/react");
  const { RecordMergeDialog } = await import("./RecordMergeDialog");
  mode = "unconfirmed";
  changed = false;
  render(<RecordMergeDialog open onOpenChange={() => {}} source={source}
    onMerged={() => {}} onResolved={() => {}} />);
  await waitFor(() => assert.ok(screen.getByRole("button", { name: /病案号 12345/ })));
  assert.equal(screen.getByRole("button", { name: "确认选择" }).hasAttribute("disabled"), true);
  fireEvent.click(screen.getByRole("button", { name: /病案号 12345/ }));
  assert.equal(within(screen.getByRole("region", { name: "已有记录" }))
    .getByText("医院 / 来源").nextElementSibling?.textContent, "未填写");
  assert.equal(screen.getByText(/相似之处：/).parentElement?.textContent,
    "相似之处：病案号、住院次数和入院日期相符");
  assert.equal(screen.getByText(/需要核对：/).parentElement?.textContent,
    "需要核对：医院未确认：已有记录没有记录医院，请对照原件核对");
  assert.equal(screen.queryByText("请核对原件中的就诊信息"), null);
  assert.equal(screen.getAllByRole<HTMLInputElement>("radio").some((radio) => radio.checked), false);
  cleanup();
});

test("admission-date merge candidate lists its check, alongside hospital when present", async () => {
  const { render, screen, fireEvent, cleanup, waitFor } = await import("@testing-library/react");
  const { RecordMergeDialog } = await import("./RecordMergeDialog");
  for (const kind of ["date", "both"] as const) {
    mode = kind;
    render(<RecordMergeDialog open onOpenChange={() => {}} source={source}
      onMerged={() => {}} onResolved={() => {}} />);
    const button = await waitFor(() => screen.getByRole("button", { name: /病案号 12345/ }));
    assert.match(button.textContent ?? "", /没有住院次数，按入院日期匹配，请核对/);
    fireEvent.click(button);
    const check = screen.getByText(/需要核对：/).parentElement?.textContent ?? "";
    assert.match(check, /没有住院次数，按入院日期匹配，请核对/);
    if (kind === "both") assert.match(check, /医院未确认/);
    assert.equal(screen.getAllByRole<HTMLInputElement>("radio").some((radio) => radio.checked), false);
    cleanup();
  }
});

test("duplicate identity confirmations appear once while distinct numbers remain visible", async () => {
  const { render, screen, fireEvent, cleanup, waitFor, within } = await import("@testing-library/react");
  const { RecordMergeDialog } = await import("./RecordMergeDialog");
  mode = "duplicates";
  changed = false;
  render(<RecordMergeDialog open onOpenChange={() => {}} source={source}
    onMerged={() => {}} onResolved={() => {}} />);
  const label = "医院甲 · 病案号 12345 · 第 2 次住院 · 2026-09-20 入院 · 3 个版本";
  const button = await waitFor(() => screen.getByRole("button", { name: label }));
  fireEvent.click(button);
  const comparison = within(screen.getByRole("region", { name: "已有记录" }));
  assert.equal(comparison.getByText("12345").textContent, "12345");
  assert.equal(comparison.getByText("2").textContent, "2");
  assert.equal(comparison.getByText("2026-09-20").textContent, "2026-09-20");
  assert.equal(comparison.getByText("A1、B2").textContent, "A1、B2");
  assert.equal(screen.queryByText(/12345、12345|2、2|2026-09-20、2026-09-20/), null);
  cleanup();
});

test("comparison, similarity and candidate label use aggregated hospitals and sources", async () => {
  const { render, screen, fireEvent, cleanup, waitFor, within } = await import("@testing-library/react");
  const { RecordMergeDialog } = await import("./RecordMergeDialog");
  mode = "aggregate";
  changed = false;
  render(<RecordMergeDialog open onOpenChange={() => {}} source={source}
    onMerged={() => {}} onResolved={() => {}} />);
  const button = await waitFor(() => screen.getByRole("button", {
    name: /医院乙、医院甲.*3 个版本/,
  }));
  fireEvent.click(button);
  assert.equal(within(screen.getByRole("region", { name: "已有记录" }))
    .getByText("医院 / 来源").nextElementSibling?.textContent,
    "医院乙、医院甲 / 来源乙、来源甲");
  assert.match(screen.getByText(/相似之处：/).parentElement?.textContent ?? "", /医院、来源.*相符/);
  cleanup();

  mode = "aggregateDisjoint";
  render(<RecordMergeDialog open onOpenChange={() => {}} source={source}
    onMerged={() => {}} onResolved={() => {}} />);
  fireEvent.click(await waitFor(() => screen.getByRole("button", { name: /医院乙.*3 个版本/ })));
  assert.doesNotMatch(screen.getByText(/相似之处：/).parentElement?.textContent ?? "", /医院|来源/);
  cleanup();
});

test("a field with an additional distinct value is not called a match", async () => {
  const { render, screen, fireEvent, cleanup, waitFor } = await import("@testing-library/react");
  const { RecordMergeDialog } = await import("./RecordMergeDialog");
  mode = "mixed";
  changed = false;
  render(<RecordMergeDialog open onOpenChange={() => {}} source={source}
    onMerged={() => {}} onResolved={() => {}} />);
  const button = await waitFor(() => screen.getByRole("button", {
    name: "医院甲 · 病案号 12345 · 住院次数 2、3 · 2026-09-20 入院 · 3 个版本",
  }));
  fireEvent.click(button);
  assert.equal(screen.getByText(/相似之处：/).parentElement?.textContent,
    "相似之处：医院、病案号和入院日期相符");
  cleanup();
});

test("candidate label omits missing visit fields", async () => {
  const { render, screen, cleanup, waitFor } = await import("@testing-library/react");
  const { RecordMergeDialog } = await import("./RecordMergeDialog");
  mode = "sparse";
  render(<RecordMergeDialog open onOpenChange={() => {}} source={source}
    onMerged={() => {}} onResolved={() => {}} />);
  await waitFor(() => assert.ok(screen.getByRole("button", { name: "来源乙 · 3 个版本" })));
  cleanup();
});

test("separate and defer choices do not submit a merge", async () => {
  const { render, screen, fireEvent, waitFor, cleanup } = await import("@testing-library/react");
  const { RecordMergeDialog } = await import("./RecordMergeDialog");
  mode = "candidate";
  changed = false;
  mergeCalls = 0;
  const messages: string[] = [];
  for (const choice of ["不是同一次，分别保留", "暂时不确定，稍后处理"]) {
    render(<RecordMergeDialog open onOpenChange={() => {}} source={source}
      onMerged={() => {}} onResolved={(message) => messages.push(message)} />);
    await waitFor(() => assert.ok(screen.getByRole("button", { name: /病案号 12345/ })));
    fireEvent.click(screen.getByRole("button", { name: /病案号 12345/ }));
    fireEvent.click(screen.getByLabelText(choice));
    fireEvent.click(screen.getByRole("button", { name: "确认选择" }));
    cleanup();
  }
  assert.equal(messages.length, 2);
  assert.equal(mergeCalls, 0);
});

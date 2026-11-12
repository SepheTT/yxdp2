/**
 * Real DOM render tests for PlatformAuthoringPanel.
 * Run with: npx tsx src/components/skill-editor/PlatformAuthoringPanel.dom.test.tsx
 */
import assert from "node:assert/strict";
import { mock } from "node:test";
import React, { useState } from "react";
import { JSDOM } from "jsdom";
import type { StructuredDraftObject } from "./types";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });

Object.defineProperty(globalThis, "window", { value: dom.window, configurable: true });
Object.defineProperty(globalThis, "document", { value: dom.window.document, configurable: true });
Object.defineProperty(globalThis, "navigator", { value: dom.window.navigator, configurable: true });
Object.defineProperty(globalThis, "HTMLElement", { value: dom.window.HTMLElement, configurable: true });
Object.defineProperty(globalThis, "HTMLInputElement", { value: dom.window.HTMLInputElement, configurable: true });
Object.defineProperty(globalThis, "HTMLTextAreaElement", { value: dom.window.HTMLTextAreaElement, configurable: true });
Object.defineProperty(globalThis, "Event", { value: dom.window.Event, configurable: true });
Object.defineProperty(globalThis, "KeyboardEvent", { value: dom.window.KeyboardEvent, configurable: true });

if (!("matchMedia" in globalThis.window)) {
  Object.defineProperty(globalThis.window, "matchMedia", {
    writable: true,
    value: () => ({
      matches: false,
      media: "",
      onchange: null,
      addListener() {},
      removeListener() {},
      addEventListener() {},
      removeEventListener() {},
      dispatchEvent() {
        return false;
      },
    }),
  });
}

if (!("ResizeObserver" in globalThis)) {
  class ResizeObserverMock {
    observe() {}
    unobserve() {}
    disconnect() {}
  }
  Object.assign(globalThis, { ResizeObserver: ResizeObserverMock });
}

Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

let passed = 0;
let failed = 0;

function serializeDraft(value: StructuredDraftObject): string {
  if (value === undefined) return "undefined";
  if (value === null) return "null";
  return JSON.stringify(value);
}

async function run() {
  const testingLibrary = await import("@testing-library/react");
  const {
    cleanup,
    fireEvent,
    render,
    waitFor,
    within,
  } = testingLibrary;
  const { PlatformAuthoringPanel } = await import("./PlatformAuthoringPanel");

  async function test(name: string, fn: () => void | Promise<void>) {
    cleanup();
    try {
      await fn();
      console.log(`  ✓ ${name}`);
      passed++;
    } catch (error) {
      console.error(`  ✗ ${name}`);
      console.error(`    ${error}`);
      failed++;
    }
  }

  function setFieldValue(element: HTMLInputElement | HTMLTextAreaElement, value: string) {
    fireEvent.input(element, { target: { value } });
    fireEvent.change(element, { target: { value } });
  }

  function Harness() {
    const [sectionSchema, setSectionSchema] = useState<StructuredDraftObject>({ schema_id: "inpatient_cn_base_v1" });
    const [factsContract, setFactsContract] = useState<StructuredDraftObject>({
      contract_id: "chart_qc_inpatient_v1",
      outputs: [],
      section_result_contract: { required_keys: ["section_index", "fails"] },
    });
    const [reportTemplate, setReportTemplate] = useState<StructuredDraftObject>({
      template_id: "chart_qc_inpatient_v1",
      header: { title: "病历质控报告" },
      sections: [],
    });
    const [authoringMeta, setAuthoringMeta] = useState<StructuredDraftObject>({
      preset_refs: { section_schema_id: "inpatient_cn_base_v1" },
    });

    return (
      <div>
        <PlatformAuthoringPanel
          sectionSchema={sectionSchema}
          factsContract={factsContract}
          reportTemplate={reportTemplate}
          authoringMeta={authoringMeta}
          inheritedValues={{ sectionSchema: { schema_id: "inherited_schema" } }}
          onSectionSchemaChange={setSectionSchema}
          onFactsContractChange={setFactsContract}
          onReportTemplateChange={setReportTemplate}
          onAuthoringMetaChange={setAuthoringMeta}
        />
        <pre data-testid="section-schema-state">{serializeDraft(sectionSchema)}</pre>
      </div>
    );
  }

  function getSectionSchemaCard(container: HTMLElement): HTMLElement {
    const label = within(container).getByText("文书切分方案");
    const card = label.closest(".border-dashed");
    if (!card) {
      throw new Error("section schema card not found");
    }
    return card as HTMLElement;
  }

  console.log("PlatformAuthoringPanel DOM render tests:");

  await test("structured list add/delete updates rendered JSON draft state", async () => {
    const view = render(<Harness />);

    const sectionList = view.getByTestId("structured-list-schema-section");
    fireEvent.click(within(sectionList).getByTestId("structured-list-add-button"));

    let sectionSchemaTextarea = view.getByPlaceholderText('{"schema_id":"inpatient_cn_base_v1","sections":[...]}') as HTMLTextAreaElement;
    await waitFor(() => {
      assert.match(sectionSchemaTextarea.value, /"sections"/);
      assert.match(sectionSchemaTextarea.value, /"code": ""/);
      assert.match(view.getByTestId("section-schema-state").textContent || "", /"sections"/);
    });

    // jsdom has no confirm dialog. Exercise both choices through the real UI.
    const confirmation = mock.method(window, "confirm", () => false);
    try {
      fireEvent.click(within(sectionList).getByTestId("structured-list-delete-0"));
      assert.equal(confirmation.mock.callCount(), 1);
      assert.equal(confirmation.mock.calls[0].arguments[0], "确定删除第 1 项吗？");
      assert.match(sectionSchemaTextarea.value, /"code": ""/, "cancelling must preserve the item");
      assert.equal(JSON.parse(view.getByTestId("section-schema-state").textContent!).sections.length, 1);

      confirmation.mock.mockImplementation(() => true);
      fireEvent.click(within(sectionList).getByTestId("structured-list-delete-0"));
      assert.equal(confirmation.mock.callCount(), 2);
      sectionSchemaTextarea = view.getByPlaceholderText('{"schema_id":"inpatient_cn_base_v1","sections":[...]}') as HTMLTextAreaElement;
      await waitFor(() => {
        assert.doesNotMatch(sectionSchemaTextarea.value, /"code": ""/);
        assert.equal(view.getByTestId("section-schema-state").textContent, '{"schema_id":"inpatient_cn_base_v1","sections":[]}');
      });
    } finally {
      confirmation.mock.restore();
    }
  });

  await test("raw JSON editor updates the structured list summary", async () => {
    const view = render(<Harness />);
    const sectionList = view.getByTestId("structured-list-schema-section");
    const sectionSchemaTextarea = view.getByPlaceholderText('{"schema_id":"inpatient_cn_base_v1","sections":[...]}') as HTMLTextAreaElement;

    setFieldValue(
      sectionSchemaTextarea,
      JSON.stringify({
        schema_id: "inpatient_cn_base_v1",
        sections: [{ code: "json_section", section_type: "JSON文书" }],
      }, null, 2),
    );

    await waitFor(() => {
      assert.match(sectionList.textContent || "", /json_section/);
      assert.match(view.getByTestId("section-schema-state").textContent || "", /json_section/);
    });
  });

  await test("raw editor controls preserve undefined/null/object draft semantics", async () => {
    const view = render(<Harness />);
    const sectionSchemaCard = getSectionSchemaCard(view.container);

    fireEvent.click(within(sectionSchemaCard).getByRole("button", { name: "设为 null" }));
    let sectionSchemaTextarea = view.getByPlaceholderText('{"schema_id":"inpatient_cn_base_v1","sections":[...]}') as HTMLTextAreaElement;
    await waitFor(() => {
      assert.equal(view.getByTestId("section-schema-state").textContent, "null");
      assert.equal(sectionSchemaTextarea.value.trim(), "null");
    });

    fireEvent.click(within(sectionSchemaCard).getByRole("button", { name: "设为继承" }));
    sectionSchemaTextarea = view.getByPlaceholderText('{"schema_id":"inpatient_cn_base_v1","sections":[...]}') as HTMLTextAreaElement;
    await waitFor(() => {
      assert.equal(view.getByTestId("section-schema-state").textContent, "undefined");
      assert.equal(sectionSchemaTextarea.value, "");
    });

    setFieldValue(
      sectionSchemaTextarea,
      JSON.stringify({ schema_id: "restored_schema", sections: [] }, null, 2),
    );
    await waitFor(() => {
      assert.match(view.getByTestId("section-schema-state").textContent || "", /restored_schema/);
    });
  });

  console.log(`\n${passed} passed, ${failed} failed`);
  cleanup();
  process.exit(failed > 0 ? 1 : 0);
}

void run();

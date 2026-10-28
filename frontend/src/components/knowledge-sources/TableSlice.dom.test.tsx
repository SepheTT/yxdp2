/**
 * 表格切片展示回归：`表题：… / 表格行：列名: 值；… / 表注：…` 这种切片要渲染成
 * "表题 + 两列表格（列名 | 值）+ 表注"，而不是挤成一段文本。
 * Run with: npx tsx src/components/knowledge-sources/TableSlice.dom.test.tsx
 */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>", { url: "http://127.0.0.1/" });
for (const [key, value] of Object.entries({
  window: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  HTMLElement: dom.window.HTMLElement,
  Element: dom.window.Element,
  Node: dom.window.Node,
  DocumentFragment: dom.window.DocumentFragment,
  getComputedStyle: dom.window.getComputedStyle.bind(dom.window),
})) {
  Object.defineProperty(globalThis, key, { value, configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });
Object.defineProperty(globalThis, "React", { value: React, configurable: true });

const TABLE_EXCERPT =
  "表题：表 7 不同 PPIs 静脉配制方法^{a}Tab 7 Preparation of different PPIs for injection\n" +
  "表格行：药品名称: 奥美拉唑；给药途径: 静脉滴注；溶媒选择: 100 mL 0.9%氯化钠注射液或100 mL 5%葡萄糖注射液b；" +
  "输注时间: 20~30 min或更长时间,当每日剂量超过60 mg时应分两次给予；配制后保存: 溶于5%葡萄糖注射液后应在6 h内使用" +
  "溶于0.9%氯化钠注射液后可在12 h内使用c；注意事项: 1.注射器应单独使用,不宜接触其他药液2.与其他药品序贯滴注时,应更换输液器";

const PROSE_EXCERPT = "老年患者应及时启动胰岛素治疗，并加强低血糖防治及注射方法宣教。";

async function main() {
  const { fireEvent, render } = await import("@testing-library/react");
  const { AnswerSourceWorkspace } = await import("./AnswerSourceWorkspace");

  const view = render(
    <AnswerSourceWorkspace
      grounding={{
        status: "used",
        scope: "kb",
        sources: [
          { source_ref: "t1", source_kind: "kb", document_id: "d1", document_name: "专家共识.pdf", page_no: 7, locator_kind: "page", excerpt: TABLE_EXCERPT, usage: "citation" },
          { source_ref: "t2", source_kind: "kb", document_id: "d2", document_name: "指南.pdf", page_no: 12, locator_kind: "page", excerpt: PROSE_EXCERPT, usage: "citation" },
        ],
      } as never}
      selectedRef={null}
      onSelectRef={() => {}}
      onOpenOriginal={() => {}}
    />,
  );

  const cards = Array.from(view.container.querySelectorAll("li"));
  assert.equal(cards.length, 2, "两张卡");

  // 第一张卡：表格切片 → 两列表格
  const table = cards[0].querySelector("table");
  assert.ok(table, "表格切片应该渲染出 <table>");
  const rowHeaders = Array.from(table.querySelectorAll("th")).map((n) => (n.textContent || "").trim());
  const rowValues = Array.from(table.querySelectorAll("td")).map((n) => (n.textContent || "").trim());
  assert.deepEqual(
    rowHeaders,
    ["药品名称", "给药途径", "溶媒选择", "输注时间", "配制后保存", "注意事项"],
    `表头应是六个列名，实际 ${JSON.stringify(rowHeaders)}`,
  );
  assert.equal(rowValues[0], "奥美拉唑", "第一行的值应是 奥美拉唑");
  assert.ok((cards[0].textContent || "").includes("表 7 不同 PPIs 静脉配制方法"), "表题要显示出来");
  assert.ok(!(table.textContent || "").includes("表格行："), "渲染成表格后不应再出现「表格行：」前缀");

  // 切片一律展开（用户口径："所有的引用切片都要展开"）：普通段落切片仍按文本展示，不该出现表格
  assert.equal(cards[1].querySelector("table"), null, "普通段落切片不应渲染成表格");
  assert.ok((cards[1].textContent || "").includes("老年患者应及时启动胰岛素治疗"), "普通段落仍按文本展示");

  console.log("表格切片展示测试: passed");
}

void main();

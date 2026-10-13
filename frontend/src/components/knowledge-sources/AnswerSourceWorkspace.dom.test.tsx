/**
 * 引用文献卡片的分组口径回归：**一份文档 = 一张卡**，同一文档被引用到的多个切片
 * 在该卡内逐条展示（每条自带页码），不会出现两张一模一样的 PDF 卡。
 *
 * 用户口径（2026-09-25）："我最终想一个 PDF，一个标题就可以了，然后它里面可以装不同的切片。"
 *
 * Run with: npx tsx src/components/knowledge-sources/AnswerSourceWorkspace.dom.test.tsx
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

const grounding = {
  status: "used",
  scope: "kb",
  sources: [
    {
      source_ref: "src-1", source_kind: "kb", document_id: "doc-1", document_name: "专家共识.pdf",
      chunk_id: "c1", page_no: 3, locator_kind: "page", excerpt: "第一段摘录（第 3 页）", usage: "citation",
    },
    {
      source_ref: "src-2", source_kind: "kb", document_id: "doc-1", document_name: "专家共识.pdf",
      chunk_id: "c2", page_no: 10, locator_kind: "page", excerpt: "第二段摘录（第 10 页）", usage: "citation",
    },
    {
      source_ref: "src-3", source_kind: "kb", document_id: "doc-2", document_name: "另一份指南.pdf",
      chunk_id: "c3", page_no: 4, locator_kind: "page", excerpt: "另一份文档的摘录", usage: "citation",
    },
  ],
};

async function main() {
  const { fireEvent, render } = await import("@testing-library/react");
  const { AnswerSourceWorkspace } = await import("./AnswerSourceWorkspace");

  const view = render(
    <AnswerSourceWorkspace
      grounding={grounding as never}
      selectedRef={null}
      onSelectRef={() => {}}
      onOpenOriginal={() => {}}
    />,
  );

  const cards = Array.from(view.container.querySelectorAll("li"));
  assert.equal(cards.length, 2, `两份文档应该只有两张卡，实际 ${cards.length}`);

  const first = cards[0].textContent || "";
  const titleOccurrences = first.split("专家共识.pdf").length - 1;
  assert.equal(titleOccurrences, 1, "同一份文档的标题在卡里只能出现一次");

  for (const expected of ["第 3 页", "第 10 页", "第一段摘录（第 3 页）", "第二段摘录（第 10 页）"]) {
    assert.ok(first.includes(expected), `第一张卡缺内容：${expected}`);
  }
  // 副标题永远是文档级的"引用 N 处"，不写页码（页码只在卡内切片上）
  assert.ok(first.includes("引用 2 处"), `多条切片的副标题应为"引用 2 处"，实际：${first.slice(0, 80)}`);

  const second = cards[1].textContent || "";
  assert.ok(second.includes("另一份指南.pdf"), "第二份文档没渲染出来");
  // 单条切片的卡：副标题同样是"引用 1 处"（不是页码）
  assert.ok(second.includes("引用 1 处"), "单条切片的副标题应为\"引用 1 处\"");
  assert.ok(!second.includes("专家共识"), "第二张卡里混进了第一份文档的内容");

  // 切片一律展开（用户口径："所有的引用切片都要展开"），页码直接出现在切片自己那一行
  const secondExpanded = cards[1].textContent || "";
  assert.ok(secondExpanded.includes("第 4 页"), "切片上的页码应始终可见（切片默认展开）");

  // 切片的页码标签是独立的一行（每条切片一个）
  const sliceLabels = Array.from(cards[0].querySelectorAll("div"))
    .map((node) => (node.textContent || "").trim())
    .filter((text) => text === "第 3 页" || text === "第 10 页");
  assert.equal(sliceLabels.length, 2, `卡内应有两条带页码的切片，实际 ${sliceLabels.length}`);

  // 卡片副标题绝不能是裸页码（用户口径：那等于给整张卡定性）
  for (const card of cards) {
    const lines = Array.from(card.querySelectorAll("div[title] + div")).map((n) => (n.textContent || "").trim());
    for (const line of lines) {
      assert.ok(!/^第 \d+ 页$/.test(line), `副标题不能是页码：${line}`);
    }
  }

  // 文件类型徽标：pdf / docx / xlsx / md / txt 各自出字样，没扩展名回落灰色文档图标
  const typed = render(
    <AnswerSourceWorkspace
      grounding={{
        status: "used",
        scope: "kb",
        sources: [
          { source_ref: "t1", source_kind: "kb", document_id: "d1", document_name: "指南.docx", page_no: 1, locator_kind: "page", excerpt: "word 摘录", usage: "citation" },
          { source_ref: "t2", source_kind: "kb", document_id: "d2", document_name: "数据.xlsx", page_no: 2, locator_kind: "page", excerpt: "excel 摘录", usage: "citation" },
          { source_ref: "t3", source_kind: "kb", document_id: "d3", document_name: "笔记.md", page_no: 3, locator_kind: "page", excerpt: "markdown 摘录", usage: "citation" },
          { source_ref: "t4", source_kind: "kb", document_id: "d4", document_name: "说明.txt", page_no: 4, locator_kind: "page", excerpt: "文本摘录", usage: "citation" },
          { source_ref: "t5", source_kind: "kb", document_id: "d5", document_name: "没有扩展名的资料", page_no: 5, locator_kind: "page", excerpt: "无扩展名摘录", usage: "citation" },
        ],
      } as never}
      selectedRef={null}
      onSelectRef={() => {}}
      onOpenOriginal={() => {}}
    />,
  );
  const typedCards = Array.from(typed.container.querySelectorAll("li"));
  assert.equal(typedCards.length, 5, "五种文件类型应是五张卡");
  const expectedLabels = ["DOCX", "XLSX", "MD", "TXT"];
  expectedLabels.forEach((label, i) => {
    assert.ok((typedCards[i].textContent || "").includes(label), `第 ${i + 1} 张卡应有 ${label} 徽标`);
  });
  const lastBadge = typedCards[4].querySelector("span[aria-hidden='true']");
  assert.ok(lastBadge && !(lastBadge.textContent || "").trim(), "没有扩展名时应用灰色文档图标（无文字）");

  console.log("引用文献分卡/切片展示测试: passed");
}

void main();

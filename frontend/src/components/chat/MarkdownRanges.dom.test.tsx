/** Run with: ./node_modules/.bin/tsx src/components/chat/MarkdownRanges.dom.test.tsx */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";

const dom = new JSDOM("<!doctype html><html><body></body></html>");
for (const [name, value] of Object.entries({
  window: dom.window,
  document: dom.window.document,
  navigator: dom.window.navigator,
  React,
})) {
  Object.defineProperty(globalThis, name, { value, configurable: true });
}
Object.assign(globalThis, { IS_REACT_ACT_ENVIRONMENT: true });

async function main() {
  const { cleanup, fireEvent, render, waitFor } = await import("@testing-library/react");
  const { MarkdownRenderer } = await import("./MarkdownRenderer");
  const { GroundedCitationMarkdown } = await import("./GroundedCitationMarkdown");
  let passed = 0;
  let failed = 0;
  async function test(name: string, check: () => void | Promise<void>) {
    try {
      await check();
      passed += 1;
      console.log(`PASS ${name}`);
    } catch (error) {
      failed += 1;
      console.error(`FAIL ${name}`, error);
    } finally {
      cleanup();
    }
  }

  for (const Renderer of [MarkdownRenderer, GroundedCitationMarkdown]) {
    const name = Renderer.name;
    await test(`${name}: multiple ranges retain every character, without deletion nodes`, () => {
      // Reproduces the delimiters that crossed out whole spans in the real answer.
      const content = ">23~40 kg 段；相邻的 >15~23 kg 段。足月儿0~8月龄、9~11月龄。";
      // Do not put '>' at line start: that is valid Markdown blockquote syntax.
      const prose = `范围：${content}`;
      const view = render(<Renderer content={prose} />);
      assert.equal(view.container.querySelector("p")?.textContent, prose);
      assert.equal(view.container.querySelector("del, s"), null);
    });

    await test(`${name}: ranges across soft line breaks and lone tildes stay literal`, () => {
      const content = "取值 1~3，\n下一范围 5~8。约 ~10，符号 ~ 保留。";
      const view = render(<Renderer content={content} />);
      assert.equal(view.container.querySelector("p")?.textContent, content);
      assert.equal(view.container.querySelector("del, s"), null);
    });

    await test(`${name}: explicit double-tilde deletion and ordinary formatting still work`, () => {
      const view = render(<Renderer content={"~~旧文字~~，~普通文字~，**强调**，[文档](https://example.test/~docs)。"} />);
      assert.equal(view.container.querySelectorAll("del").length, 1);
      assert.equal(view.container.querySelector("del")?.textContent, "旧文字");
      assert.ok(view.container.textContent?.includes("~普通文字~"));
      assert.equal(view.container.querySelector("strong")?.textContent, "强调");
      assert.equal(view.getByRole("link").getAttribute("href"), "https://example.test/~docs");
    });

    await test(`${name}: GFM table cells preserve ranges`, () => {
      const view = render(<Renderer content={"| 项目 | 范围 |\n| --- | --- |\n| 甲 | 1~3、5~8 |"} />);
      assert.equal(view.container.querySelectorAll("table").length, 1);
      assert.equal(view.container.querySelectorAll("td")[1].textContent, "1~3、5~8");
      assert.equal(view.container.querySelector("del, s"), null);
    });

    await test(`${name}: escaped text and inline code retain literal tildes`, () => {
      const view = render(<Renderer content={"\\~保留\\~，`~原文~ 1~3 ~~不是删除~~`"} />);
      assert.equal(view.container.querySelector("p")?.textContent, "~保留~，~原文~ 1~3 ~~不是删除~~");
      assert.equal(view.container.querySelector("code")?.textContent, "~原文~ 1~3 ~~不是删除~~");
      assert.equal(view.container.querySelector("del, s"), null);
    });

    await test(`${name}: source code blocks retain tildes and rich-text markers`, async () => {
      const raw = "~原文~ 1~3 ~~不是删除~~\n<!--限定--> [文字](https://example.test)";
      const view = render(<Renderer content={`\`\`\`text\n${raw}\n\`\`\``} />);
      await waitFor(() => {
        const lines = Array.from(view.container.querySelectorAll("pre code > span.block"));
        assert.equal(lines.map((line) => line.textContent || "").join("\n"), raw);
      });
      assert.equal(view.container.querySelector("del, s, a"), null);
    });
  }

  await test("MarkdownRenderer: Chinese punctuation beside bold markers keeps labels and adjacent text", () => {
    const content = "**用法用量：**一次；**资料数：**19。\n\n甲**（适用于检查）**乙。";
    const view = render(<MarkdownRenderer content={content} />);
    assert.deepEqual(Array.from(view.container.querySelectorAll("strong"), (node) => node.textContent),
      ["用法用量：", "资料数：", "（适用于检查）"]);
    assert.equal(view.container.querySelector("p")?.textContent, "用法用量：一次；资料数：19。");
    assert.equal(view.container.querySelectorAll("p")[1].textContent, "甲（适用于检查）乙。");
  });

  await test("MarkdownRenderer: recovery leaves escaped delimiters, code, links, and normal emphasis intact", () => {
    const content = "\\**保留：**字面，**修复：**中文。 `**代码：**原样` [链接](https://example.test/**path**)，*原斜体*。";
    const view = render(<MarkdownRenderer content={content} />);
    assert.deepEqual(Array.from(view.container.querySelectorAll("strong"), (node) => node.textContent), ["修复："]);
    assert.ok(view.container.textContent?.includes("**保留：**字面，修复：中文。"));
    assert.equal(view.container.querySelector("code")?.textContent, "**代码：**原样");
    assert.equal(view.getByRole("link").getAttribute("href"), "https://example.test/**path**");
    assert.equal(view.container.querySelector("em")?.textContent, "原斜体");
  });

  await test("MarkdownRenderer: recovery does not rewrite GFM table or soft-line indentation", () => {
    const view = render(<MarkdownRenderer content={"| 项目 |\n| --- |\n| **说明：**内容 |\n\n- **开头：**内容\n  **随后：**详情"} />);
    assert.equal(view.container.querySelector("td")?.textContent, "说明：内容");
    assert.equal(view.container.querySelector("li")?.textContent, "开头：内容\n随后：详情");
    assert.equal(view.container.querySelectorAll("strong").length, 3);
  });

  await test("grounded citations remain interactive between literal ranges", () => {
    let selected = "";
    const source = {
      source_ref: "range-source", source_kind: "kb" as const,
      document_id: "range-document", document_name: "范围资料",
      chunk_id: "range-chunk", page_no: 2, locator_kind: "chunk" as const,
      excerpt: "范围 1~3、5~8。", usage: "citation" as const,
    };
    const view = render(
      <GroundedCitationMarkdown
        content="范围 1~3 [1]，范围 5~8。"
        grounding={{ status: "used", scope: "skill_kb", sources: [source] }}
        onSelectSource={(ref) => { selected = ref; }}
      />,
    );
    assert.equal(view.container.querySelector("p")?.textContent, "范围 1~3 [1]，范围 5~8。");
    assert.equal(view.container.querySelector("del, s"), null);
    fireEvent.click(view.getByTestId("pi-inline-citation"));
    assert.equal(selected, source.source_ref);
  });
  console.log(`${passed} passed, ${failed} failed`);
  if (failed) process.exitCode = 1;
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});

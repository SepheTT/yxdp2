/** Run with: ./node_modules/.bin/tsx src/components/chat/MarkdownRanges.dom.test.tsx */
import assert from "node:assert/strict";
import React from "react";
import { JSDOM } from "jsdom";
import type { Root } from "mdast";
import type { Components } from "react-markdown";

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
  const { sourceCitationPlugin } = await import("./SourceQaSources");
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

  await test("MarkdownRenderer: extensions can place sources after blocks without overriding built-in citation and code", async () => {
    const opened: string[] = [];
    function sourcePlacement() {
      return (tree: Root) => {
        for (const node of tree.children) {
          if (node.type === "paragraph" && node.children.some(child => String(child.type) === "sourceCitation")) {
            node.data = { ...node.data, hProperties: { "data-location": "paragraph" } };
            node.children.push({
              type: "emphasis", data: { hName: "button", hProperties: { "data-qa-ref": "qa-1" } },
              children: [{ type: "text", value: "[qa-1]" }],
            });
          }
          if (node.type === "table") node.data = { ...node.data, hProperties: { "data-location": "table" } };
          if (node.type === "list") {
            for (const item of node.children) item.data = { hProperties: { "data-location": "list" } };
          }
        }
      };
    }
    const view = render(<MarkdownRenderer
      content={"**结论：**依据 [S1]，范围 1~3。\n\n- 清单项目\n\n| 项目 |\n| --- |\n| 结果 |\n\n```text\n[S1] **原样**\n```"}
      citationIds={["S1"]}
      onCitationClick={id => opened.push(id)}
      remarkPlugins={[sourcePlacement]}
      components={{
        p: ({ children, node }) => <><p>{children}</p>{node?.properties?.["data-location"] && <aside>段落出处</aside>}</>,
        li: ({ children, node }) => <li>{children}{node?.properties?.["data-location"] && <aside>列表出处</aside>}</li>,
        table: ({ children, node }) => <><table>{children}</table>{node?.properties?.["data-location"] && <aside>表格出处</aside>}</>,
        button: ({ node }) => <button type="button"
          onClick={() => opened.push(String(node?.properties?.["data-qa-ref"]))}>自定义出处</button>,
        pre: () => <pre>自定义代码块</pre>,
        code: ({ children }) => <code>{children}</code>,
      }}
    />);
    assert.equal(view.container.querySelector("p + aside")?.textContent, "段落出处");
    assert.equal(view.container.querySelector("li > aside")?.textContent, "列表出处");
    assert.equal(view.container.querySelector("table + aside")?.textContent, "表格出处");
    assert.equal(view.container.querySelector("strong")?.textContent, "结论：");
    assert.match(view.container.querySelector("p")?.textContent ?? "", /1~3/);
    fireEvent.click(view.getByRole("button", { name: "查看来源S1" }));
    fireEvent.click(view.getByRole("button", { name: "自定义出处" }));
    assert.deepEqual(opened, ["S1", "qa-1"]);
    assert.equal(view.queryByText("自定义代码块"), null);
    await waitFor(() => assert.equal(view.container.querySelector("pre code")?.textContent?.trim(), "[S1] **原样**"));
  });

  await test("MarkdownRenderer: closing a custom source card restores focus to the original citation button", () => {
    const OpenSource = React.createContext<(trigger: HTMLButtonElement) => void>(() => {});
    const components: Components = {
      button: function SourceButton({ children }) {
        const open = React.useContext(OpenSource);
        return <button type="button" onClick={event => open(event.currentTarget)}>{children}</button>;
      },
    };
    const remarkPlugins = [sourceCitationPlugin(new Set(["S1"]))];
    function Answer() {
      const [trigger, setTrigger] = React.useState<HTMLButtonElement | null>(null);
      return <OpenSource.Provider value={setTrigger}>
        <MarkdownRenderer content="结论[S1]" components={components} remarkPlugins={remarkPlugins} />
        {trigger && <aside aria-label="原文">
          <button type="button" onClick={() => {
            setTrigger(null);
            trigger.focus();
          }}>收起原文</button>
        </aside>}
      </OpenSource.Provider>;
    }
    const view = render(<Answer />);
    const cite = view.getByRole("button", { name: "[S1]" });
    fireEvent.click(cite);
    const close = view.getByRole("button", { name: "收起原文" });
    close.focus();
    fireEvent.click(close);
    assert.equal(view.queryByRole("button", { name: "收起原文" }), null);
    assert.ok(document.activeElement === cite, "focus returns to the original citation button");
  });

  await test("MarkdownRenderer: built-in citation keeps the same button and uses the current callback", () => {
    const opened: string[] = [];
    const view = render(<MarkdownRenderer content="结论[S1]" citationIds={["S1"]}
      onCitationClick={id => opened.push(`old:${id}`)} />);
    const cite = view.getByRole("button", { name: "查看来源S1" });
    cite.focus();
    view.rerender(<MarkdownRenderer content="结论[S1]" citationIds={["S1", "S2"]}
      onCitationClick={id => opened.push(`current:${id}`)} />);
    assert.ok(document.activeElement === cite, "a new callback and citation array keep the focused button");
    fireEvent.click(cite);
    assert.deepEqual(opened, ["current:S1"]);
  });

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

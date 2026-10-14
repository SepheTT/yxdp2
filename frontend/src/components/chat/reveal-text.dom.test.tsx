/**
 * 假流式分块显现回归：切块只落在 markdown 安全边界上，且只影响显示、不改正文。
 * Run with: npx tsx src/components/chat/reveal-text.dom.test.tsx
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

const SAMPLE = [
  "第一段：奥美拉唑静脉滴注的溶媒选择。",
  "",
  "| 药品名称 | 溶媒选择 |",
  "| --- | --- |",
  "| 奥美拉唑 | 100 mL 0.9% 氯化钠注射液 |",
  "",
  "- 第一条注意事项",
  "- 第二条注意事项",
  "",
  "第四段是一句很长的话，用来验证超长行会按句号切开，而不是一次吐出几百个字符，这样才有逐行出现的效果；第二句继续加长，确保整段明显超过单块字符上限；第三句再补一点，让切分结果稳定多于一块。",
].join("\n");

async function main() {
  const { render, cleanup } = await import("@testing-library/react");
  const {
    revealDurationMsFor,
    revealedSegments,
    splitRevealSegments,
    useRevealedSegments,
  } = await import("./reveal-text");

  const segments = splitRevealSegments(SAMPLE);
  assert.ok(segments.length >= 5, `应切成多块，实际 ${segments.length}`);

  // 表格整块保留（拆开就不是表格了）
  const tableSegment = segments.find((segment) => segment.includes("| 药品名称 |"));
  assert.ok(tableSegment, "表格应作为一个整块");
  assert.ok(tableSegment.includes("| 奥美拉唑 |"), "表格行必须和表头留在同一块");
  assert.ok(!segments.some((segment) => segment.trim() === "| --- | --- |"), "表格分割行不能被单独切出来");

  // 列表整块保留
  const listSegment = segments.find((segment) => segment.startsWith("- 第一条"));
  assert.ok(listSegment && listSegment.includes("- 第二条"), "列表应作为一个整块");

  // 超长行按句切开（切点落在句号/分号后，第二句会成为一个独立的块）
  const longPieceStarts = segments.filter((segment) => (
    segment.startsWith("第四段") || segment.startsWith("用来验证") || segment.startsWith("第二句") || segment.startsWith("第三句")
  ));
  assert.ok(longPieceStarts.length >= 2, `超长段落应按句切成多块，实际 ${longPieceStarts.length}`);

  // 不播放（刷新 / 历史 / 失败）：全部块立刻显示、没有动画标记
  const off = revealedSegments(SAMPLE, null);
  assert.equal(off.segments.length, segments.length, "不播放时必须显示全部块");
  assert.equal(off.revealing, false);
  assert.equal(off.newestIndex, -1);
  assert.equal(
    off.segments.join("").replace(/\s+/g, ""),
    SAMPLE.replace(/\s+/g, ""),
    "不播放时内容必须与原文一致",
  );

  // 起点：只显示第一块，且标记为"正在显现"
  const atStart = revealedSegments(SAMPLE, 0);
  assert.equal(atStart.segments.length, 1, "起点只显示第一块");
  assert.equal(atStart.revealing, true);
  assert.equal(atStart.newestIndex, 0);

  // 起播时刻在未来（2026-09-29 口径："思考过程收起后，回复延时出现"）：一个字都不出。
  // 不能退回"显示全部"，否则会先闪全文、下一帧再回退成第一块。
  const beforeStart = revealedSegments(SAMPLE, -300);
  assert.equal(beforeStart.segments.length, 0, "起播时刻之前必须一个字都不显示");
  assert.equal(beforeStart.revealing, true, "空档期仍算'正在显现'（引用块/角标要等显现完再出）");

  // 播完：切块拼回去（只差空白）等于原文
  const done = revealedSegments(SAMPLE, revealDurationMsFor(segments.length) + 10);
  assert.equal(done.segments.length, segments.length, "播完必须显示全部块");
  assert.equal(done.revealing, false);
  const rejoined = done.segments.join("").replace(/\s+/g, "");
  assert.equal(rejoined, SAMPLE.replace(/\s+/g, ""), "切块拼回应与原文一致（忽略空白）");

  // 中途：块数单调增加
  const interval = revealDurationMsFor(segments.length) / Math.max(1, segments.length - 1);
  const midway = revealedSegments(SAMPLE, Math.round(interval * 2));
  assert.ok(midway.segments.length > atStart.segments.length, "中途应比起点多");
  assert.ok(midway.segments.length < segments.length, "中途应还没显示完");

  // hook：同一个 startedAt 重挂载后继续（落库消息替换流式消息的场景）
  function Probe({ startedAt }: { startedAt: number | null }) {
    const revealed = useRevealedSegments(SAMPLE, startedAt);
    return <div data-testid="probe">{revealed.segments.join("\n")}</div>;
  }

  const early = render(<Probe startedAt={Date.now()} />);
  const earlyText = early.container.querySelector('[data-testid="probe"]')?.textContent || "";
  assert.ok(earlyText.length < SAMPLE.replace(/\s+/g, "").length, "起点应只显示部分正文");
  cleanup();

  const late = render(<Probe startedAt={Date.now() - revealDurationMsFor(segments.length) - 100} />);
  const lateText = late.container.querySelector('[data-testid="probe"]')?.textContent || "";
  assert.equal(lateText.replace(/\s+/g, ""), SAMPLE.replace(/\s+/g, ""), "起点早于总时长时应整段显示");
  cleanup();

  console.log("假流式分块显现测试: passed");
}

void main();

/**
 * 报告「引用原文」附录的解析：后端排出来的固定行要拆成卡片数据，
 * 正文不能因为多了/少了附录而变样。
 */
import assert from "node:assert/strict";
import test from "node:test";

import { parseCitationQuote, splitCitationAppendix } from "./report-citations";

const REPORT = [
  "## 基本信息与临床背景",
  "姓名：李秀美；性别：女；年龄：81岁[S1]",
  "",
  "## 引用原文",
  "",
  "[S1] 病历事实（病案首页 第3页）",
  "//# 病案首页",
  "//## 患者基本信息",
  "- 患者ID: c0171270",
  "- 患者姓名: 李秀美",
  "",
  "[S2] 病历事实",
  "患者平素身体健康状况差。",
  "无药物过敏史。",
  "",
].join("\n");

test("附录拆成卡片，正文保留附录之前的内容", () => {
  const { body, citations } = splitCitationAppendix(REPORT);
  assert.equal(body, "## 基本信息与临床背景\n姓名：李秀美；性别：女；年龄：81岁[S1]");
  assert.equal(citations.length, 2);
  assert.deepEqual(
    citations.map((item) => [item.id, item.label, item.where]),
    [
      ["S1", "病历事实", "病案首页 第3页"],
      ["S2", "病历事实", ""],
    ],
  );
  assert.deepEqual(citations[0].nodes, [
    { kind: "section", text: "病案首页" },
    { kind: "label", text: "患者基本信息" },
    { kind: "field", key: "患者ID", value: "c0171270" },
    { kind: "field", key: "患者姓名", value: "李秀美" },
  ]);
  assert.deepEqual(citations[1].nodes, [
    { kind: "text", text: "患者平素身体健康状况差。" },
    { kind: "text", text: "无药物过敏史。" },
  ]);
});

test("没有附录时正文原样返回", () => {
  const text = "## 结论\n没有问题。";
  assert.deepEqual(splitCitationAppendix(text), { body: text, citations: [] });
});

test("附录里一条引用都认不出时不丢正文", () => {
  const text = "## 结论\n没有问题。\n\n## 引用原文\n（本次没有引用）";
  assert.deepEqual(splitCitationAppendix(text), { body: text, citations: [] });
});

test("原文片段的固定行：转义标题、带冒号的字段、无冒号的条目", () => {
  assert.deepEqual(
    parseCitationQuote("//# 药品信息\n- 剂量: 1.0\n- 给药途径: 雾化吸入\n- 无过敏史"),
    [
      { kind: "section", text: "药品信息" },
      { kind: "field", key: "剂量", value: "1.0" },
      { kind: "field", key: "给药途径", value: "雾化吸入" },
      { kind: "text", text: "无过敏史" },
    ],
  );
});

test("长句里的冒号不当成字段", () => {
  const nodes = parseCitationQuote(
    "患者目前口服缬沙坦氢氯噻嗪片、苯磺酸氨氯地平片各早1片，血压控制较差：需调整",
  );
  assert.equal(nodes.length, 1);
  assert.equal(nodes[0].kind, "text");
});

test("空引用给出空节点列表", () => {
  assert.deepEqual(parseCitationQuote(""), []);
  assert.deepEqual(parseCitationQuote(null), []);
});

test("read-time consulted sources share the existing appendix and retain clickable ids", () => {
  const content = "原正文 [S1]\n\n## 本次查阅资料\n\n查阅不代表结论已验证。[S2]\n\n## 引用原文\n[S1] 病历原文\n旧片段\n\n[S2] 查阅资料（合成规范.pdf 第3页；未通过依据核对，需人工核实）\n规范片段";
  const { body, citations } = splitCitationAppendix(content);
  assert.ok(body.startsWith("原正文 [S1]"));
  assert.ok(body.includes("本次查阅资料"));
  assert.deepEqual(citations.map(citation => citation.id), ["S1", "S2"]);
  assert.ok(citations[1].where.includes("未通过依据核对"));
});

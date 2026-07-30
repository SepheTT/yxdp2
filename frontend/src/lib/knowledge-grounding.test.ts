import assert from "node:assert/strict";
import {
  answerSourceGroups,
  bindLiveKnowledgeGrounding,
  boundKnowledgeGroundingFromMessage,
  knowledgeGroundingFromDataPart,
  knowledgeGroundingFromMessage,
  type KnowledgeGrounding,
} from "./knowledge-grounding";

let passed = 0;
let failed = 0;

function test(name: string, fn: () => void) {
  try {
    fn();
    console.log(`  ✓ ${name}`);
    passed += 1;
  } catch (error) {
    console.error(`  ✗ ${name}`);
    console.error(error);
    failed += 1;
  }
}

function source(overrides: Record<string, unknown> = {}) {
  return {
    source_ref: "src-1",
    source_kind: "kb",
    document_id: "doc-1",
    document_name: "抗菌药物临床应用指导原则",
    chunk_id: "chunk-1",
    page_no: 12,
    locator_kind: "chunk",
    excerpt: "围手术期预防用药一般不超过 24 小时。",
    usage: "citation",
    runtime_owner: "chat",
    origin_run_id: null,
    ...overrides,
  };
}

function grounding(overrides: Record<string, unknown> = {}): KnowledgeGrounding {
  return {
    status: "used",
    scope: "system_kb",
    sources: [source()],
    ...overrides,
  } as KnowledgeGrounding;
}

console.log("Knowledge grounding adapter tests:");

test("a used projection becomes one group per document", () => {
  const groups = answerSourceGroups(grounding());
  assert.equal(groups.length, 1);
  assert.equal(groups[0].documentName, "抗菌药物临床应用指导原则");
  assert.equal(groups[0].locatorLabel, "第 12 页");
  assert.deepEqual(groups[0].excerpts, ["围手术期预防用药一般不超过 24 小时。"]);
});

test("non-used statuses and empty source lists render nothing", () => {
  for (const status of ["not_used", "unavailable", "error"]) {
    assert.deepEqual(answerSourceGroups(grounding({ status })), []);
  }
  assert.deepEqual(answerSourceGroups(grounding({ sources: [] })), []);
  assert.deepEqual(answerSourceGroups(null), []);
  assert.deepEqual(answerSourceGroups(undefined), []);
  assert.deepEqual(answerSourceGroups({ status: "used" }), []);
});

test("several hits in one document collapse into one group with each locator", () => {
  const groups = answerSourceGroups(grounding({
    sources: [
      source({ source_ref: "src-1", chunk_id: "c1", page_no: 12, excerpt: "第一段" }),
      source({ source_ref: "src-2", chunk_id: "c2", page_no: 30, excerpt: "第二段" }),
      source({ source_ref: "src-3", chunk_id: "c3", page_no: 30, excerpt: "第三段" }),
      source({ source_ref: "src-4", document_id: "doc-2", document_name: "说明书", chunk_id: "c4", page_no: 3 }),
    ],
  }));
  assert.equal(groups.length, 2);
  assert.equal(groups[0].locatorLabel, "第 12 页 · 第 30 页");
  // At most two excerpts per document keeps the popover readable.
  assert.deepEqual(groups[0].excerpts, ["第一段", "第二段"]);
  assert.equal(groups[1].documentName, "说明书");
});

test("many locators in one document are capped with a count", () => {
  const groups = answerSourceGroups(grounding({
    sources: [1, 2, 3, 4, 5].map((page) => source({
      source_ref: `src-${page}`,
      chunk_id: `c${page}`,
      page_no: page,
      excerpt: "",
    })),
  }));
  assert.equal(groups[0].locatorLabel, "第 1 页 · 第 2 页 · 第 3 页 等 5 处");
});

test("a reference-file source states that it has no page, and invents no excerpt", () => {
  const groups = answerSourceGroups(grounding({
    sources: [source({
      locator_kind: "reference_file",
      chunk_id: null,
      page_no: null,
      excerpt: null,
    })],
  }));
  assert.equal(groups[0].locatorLabel, "参考文件（未定位页码）");
  assert.deepEqual(groups[0].excerpts, []);
});

test("a chunk source without a page says so instead of guessing one", () => {
  const groups = answerSourceGroups(grounding({
    sources: [source({ page_no: null })],
  }));
  assert.equal(groups[0].locatorLabel, "未标注页码");
});

test("sources without host identity or a known locator are dropped", () => {
  assert.deepEqual(
    answerSourceGroups(grounding({
      sources: [
        source({ document_name: "" }),
        source({ document_id: "" }),
        source({ locator_kind: "paragraph" }),
        "not-an-object",
      ],
    })),
    [],
  );
});

test("display groups expose no internal identifiers", () => {
  const groups = answerSourceGroups(grounding());
  const serialized = JSON.stringify(groups);
  assert.equal(serialized.includes("src-1"), false);
  assert.equal(serialized.includes("chunk-1"), false);
  assert.equal(serialized.includes("doc-1"), true, "document_id is only the grouping key");
  assert.deepEqual(Object.keys(groups[0]).sort(), ["documentName", "excerpts", "key", "locatorLabel"]);
});

test("only a well-formed knowledge_grounding data part is accepted", () => {
  const part = { type: "knowledge_grounding", message_id: "backend-msg-1", knowledge_grounding: grounding() };
  const parsed = knowledgeGroundingFromDataPart(part);
  assert.equal(parsed?.messageId, "backend-msg-1");
  // Identity is preserved so downstream memo comparisons stay meaningful.
  assert.equal(parsed?.grounding, part.knowledge_grounding);
  assert.equal(knowledgeGroundingFromDataPart({ type: "run_progress" }), null);
  assert.equal(knowledgeGroundingFromDataPart({ type: "knowledge_grounding", knowledge_grounding: grounding() }), null);
  assert.equal(knowledgeGroundingFromDataPart({ type: "knowledge_grounding", message_id: "m", knowledge_grounding: { status: "weird", sources: [] } }), null);
  assert.equal(knowledgeGroundingFromDataPart({ type: "document-grounded-answer", message_id: "m" }), null);
});

test("history messages restore the same payload, ordinary messages restore nothing", () => {
  const payload = grounding();
  assert.equal(knowledgeGroundingFromMessage({ id: "m1", knowledgeGrounding: payload }), payload);
  assert.equal(knowledgeGroundingFromMessage({ id: "m1", content: "普通回答" }), null);
  assert.equal(knowledgeGroundingFromMessage({ id: "m1", knowledgeGrounding: { sources: [] } }), null);
  assert.equal(knowledgeGroundingFromMessage(null), null);
});

test("an unmerged history message owns its own row id", () => {
  const payload = grounding();
  const bound = boundKnowledgeGroundingFromMessage({
    id: "m1",
    knowledgeGrounding: payload,
    knowledgeGroundingMessageId: "m1",
  });
  assert.equal(bound?.grounding, payload);
  assert.equal(bound?.messageId, "m1");
});

test("a merged history message keeps the owner row id, not the UI message id", () => {
  // The adapter merged rows m1+m2 into one UI message named after m1, while the
  // grounding came from m2 — the preview endpoints must be told m2.
  const payload = grounding();
  const bound = boundKnowledgeGroundingFromMessage({
    id: "m1",
    knowledgeGrounding: payload,
    knowledgeGroundingMessageId: "m2",
  });
  assert.equal(bound?.grounding, payload);
  assert.equal(bound?.messageId, "m2");
  assert.notEqual(bound?.messageId, "m1");
});

test("a grounding without an owner id binds to no row instead of guessing one", () => {
  assert.equal(
    boundKnowledgeGroundingFromMessage({ id: "m1", knowledgeGrounding: grounding() }),
    null,
    "no owner id means no guessed fallback to message.id",
  );
  assert.equal(
    boundKnowledgeGroundingFromMessage({ id: "m1", knowledgeGroundingMessageId: "m2" }),
    null,
    "an owner id without a valid payload restores nothing",
  );
  assert.equal(boundKnowledgeGroundingFromMessage({ id: "m1", content: "普通回答" }), null);
});

console.log("Live data-part binding tests:");

const assistantTurn = [
  { id: "user-1", role: "user" },
  { id: "assistant-1", role: "assistant" },
];

test("a live part binds to the assistant message being streamed", () => {
  const payload = grounding();
  const result = bindLiveKnowledgeGrounding({
    state: {},
    dataParts: [{ type: "knowledge_grounding", message_id: "backend-1", knowledge_grounding: payload }],
    messages: assistantTurn,
    boundMessageIds: new Set(),
  });
  assert.deepEqual(result.consumedMessageIds, ["backend-1"]);
  assert.equal(result.state["assistant-1"].grounding, payload);
  // Keyed by the client-side id, but the owner is the part's backend row id.
  assert.equal(result.state["assistant-1"].messageId, "backend-1");
  assert.notEqual(result.state["assistant-1"].messageId, "assistant-1");
});

test("nothing is bound or consumed when no assistant message exists yet", () => {
  const result = bindLiveKnowledgeGrounding({
    state: {},
    dataParts: [{ type: "knowledge_grounding", message_id: "backend-1", knowledge_grounding: grounding() }],
    messages: [{ id: "user-1", role: "user" }],
    boundMessageIds: new Set(),
  });
  assert.deepEqual(result.consumedMessageIds, []);
  assert.deepEqual(result.state, {});
});

test("an already-consumed part never re-binds to a later turn's message", () => {
  const parts = [{ type: "knowledge_grounding", message_id: "backend-1", knowledge_grounding: grounding() }];
  const first = bindLiveKnowledgeGrounding({
    state: {},
    dataParts: parts,
    messages: assistantTurn,
    boundMessageIds: new Set(),
  });
  const second = bindLiveKnowledgeGrounding({
    state: first.state,
    dataParts: parts,
    messages: [...assistantTurn, { id: "user-2", role: "user" }, { id: "assistant-2", role: "assistant" }],
    boundMessageIds: new Set(first.consumedMessageIds),
  });
  assert.equal(second.state, first.state, "state identity is untouched when there is nothing fresh");
  assert.deepEqual(second.consumedMessageIds, []);
  assert.equal(second.state["assistant-2"], undefined);
});

test("the first part of a multi-round turn wins, matching the history adapter", () => {
  const firstRound = grounding({ sources: [source({ document_name: "第一轮文档" })] });
  const secondRound = grounding({ sources: [source({ document_name: "第二轮文档" })] });
  const first = bindLiveKnowledgeGrounding({
    state: {},
    dataParts: [{ type: "knowledge_grounding", message_id: "backend-1", knowledge_grounding: firstRound }],
    messages: assistantTurn,
    boundMessageIds: new Set(),
  });
  const second = bindLiveKnowledgeGrounding({
    state: first.state,
    dataParts: [{ type: "knowledge_grounding", message_id: "backend-2", knowledge_grounding: secondRound }],
    messages: assistantTurn,
    boundMessageIds: new Set(first.consumedMessageIds),
  });
  assert.equal(second.state["assistant-1"].grounding, firstRound);
  assert.equal(second.state["assistant-1"].messageId, "backend-1", "the owner id wins with its payload");
  assert.deepEqual(second.consumedMessageIds, ["backend-2"]);
});

test("unrelated data parts leave the state identity untouched", () => {
  const state = {};
  const result = bindLiveKnowledgeGrounding({
    state,
    dataParts: [{ type: "run_progress", toolCallId: "t1" }, { type: "error", message: "boom" }],
    messages: assistantTurn,
    boundMessageIds: new Set(),
  });
  assert.equal(result.state, state);
  assert.deepEqual(result.consumedMessageIds, []);
});

if (failed > 0) process.exit(1);
console.log(`${passed} passed, ${failed} failed`);

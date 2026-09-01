import { strict as assert } from "node:assert";

import {
  answerModeForQuestion,
  isExplicitEvidenceOnlyQuestion,
  kbAnswerActionsForStatus,
  kbFastAnswerFromDataPart,
  kbFastAnswerFromMessage,
  latestKbFastAnswerScope,
  normalizeKbFastAnswerStatus,
  questionForAssistantAtIndex,
  shouldRecommendDeepAnalysis,
} from "./kb-answer-routing";

assert.equal(answerModeForQuestion("fast_answer", "普通知识库问题"), "fast_answer");
assert.equal(answerModeForQuestion("fast_answer", "只看原文，不要总结"), "evidence_first");
assert.equal(answerModeForQuestion("fast_answer", "请给我出处和页码"), "evidence_first");
assert.equal(
  answerModeForQuestion("deep_agent", "给出处"),
  "deep_agent",
  "an explicitly selected Deep turn must not be silently rerouted",
);
for (const phrase of ["只看原文", "给出处", "给页码", "不要总结"]) {
  assert.equal(isExplicitEvidenceOnlyQuestion(`请${phrase}`), true, phrase);
}
for (const question of [
  "根据原文帮我解释",
  "原文中的治疗方案是什么意思",
  "请分析这段原文",
  "这个原文结论可靠吗",
]) {
  assert.equal(isExplicitEvidenceOnlyQuestion(question), false, question);
  assert.equal(answerModeForQuestion("fast_answer", question), "fast_answer", question);
}

for (const phrase of ["综合多份文档", "对比多个指南", "分步骤分析", "制定完整方案", "评价全部证据"]) {
  assert.equal(shouldRecommendDeepAnalysis(`请${phrase}`), true, phrase);
}
assert.equal(shouldRecommendDeepAnalysis("普通事实问题"), false);
assert.equal(
  answerModeForQuestion("fast_answer", "请综合多份文档"),
  "fast_answer",
  "recommendations are question-only hints and never auto-route",
);

assert.deepEqual(kbAnswerActionsForStatus("succeeded"), ["view_sources", "deep_analysis"]);
assert.deepEqual(kbAnswerActionsForStatus("retrieval_empty"), [
  "view_sources",
  "deep_analysis",
  "narrow_question",
]);
assert.deepEqual(kbAnswerActionsForStatus("evidence_insufficient"), [
  "view_sources",
  "deep_analysis",
  "narrow_question",
]);
assert.deepEqual(kbAnswerActionsForStatus("generation_incomplete"), ["regenerate", "view_sources"]);
assert.deepEqual(kbAnswerActionsForStatus("model_error"), ["regenerate", "view_sources"]);
assert.deepEqual(kbAnswerActionsForStatus("citation_invalid"), ["view_sources", "regenerate"]);
assert.deepEqual(kbAnswerActionsForStatus("citation_missing"), ["view_sources", "regenerate"]);
assert.deepEqual(
  kbAnswerActionsForStatus("source_conflict"),
  ["select_document"],
  "a source conflict must never offer automatic Deep analysis",
);

assert.equal(normalizeKbFastAnswerStatus("retrieval_error"), "evidence_insufficient");
assert.equal(normalizeKbFastAnswerStatus("source_unavailable"), "evidence_insufficient");
assert.equal(normalizeKbFastAnswerStatus("model_visible_output_empty"), "generation_incomplete");
assert.equal(normalizeKbFastAnswerStatus("unknown"), null);

assert.deepEqual(
  kbFastAnswerFromMessage({
    kbFastAnswer: {
      status: "succeeded",
      answerMode: "fast_answer",
      selectedDocumentIds: ["doc-a"],
      selectedCollectionIds: ["collection-a"],
    },
  }),
  {
    status: "succeeded",
    rawStatus: "succeeded",
    answerMode: "fast_answer",
    selectedDocumentIds: ["doc-a"],
    selectedCollectionIds: ["collection-a"],
  },
);
assert.deepEqual(
  kbFastAnswerFromDataPart({
    type: "kb_fast_answer",
    message_id: "assistant-1",
    status: "citation_invalid",
    answer_mode: "fast_answer",
    selected_document_ids: ["doc-b"],
    selected_collection_ids: [],
  }),
  {
    messageId: "assistant-1",
    status: "citation_invalid",
    rawStatus: "citation_invalid",
    answerMode: "fast_answer",
    selectedDocumentIds: ["doc-b"],
    selectedCollectionIds: [],
  },
);
assert.equal(kbFastAnswerFromDataPart({ type: "kb_fast_answer", status: "succeeded" }), null);

assert.deepEqual(
  kbFastAnswerFromMessage({
    kbFastAnswer: {
      status: "succeeded",
      answerMode: "fast_answer",
      selectedDocumentIds: ["doc-a", "doc-a"],
      selectedCollectionIds: [],
    },
  }),
  {
    status: "succeeded",
    rawStatus: "succeeded",
    answerMode: "fast_answer",
    selectedDocumentIds: [],
    selectedCollectionIds: [],
  },
  "a malformed persisted scope must fail closed rather than partially project",
);

const multiTurnMessages = [
  { role: "user", content: "问题一" },
  {
    role: "assistant",
    content: "回答一",
    kbFastAnswer: {
      status: "succeeded",
      answerMode: "fast_answer",
      selectedDocumentIds: ["doc-a"],
      selectedCollectionIds: [],
    },
  },
  { role: "user", content: "问题二" },
  {
    role: "assistant",
    content: "回答二",
    kbFastAnswer: {
      status: "retrieval_empty",
      answerMode: "fast_answer",
      selectedDocumentIds: ["doc-b"],
      selectedCollectionIds: [],
    },
  },
];
assert.equal(questionForAssistantAtIndex(multiTurnMessages, 1), "问题一");
assert.equal(questionForAssistantAtIndex(multiTurnMessages, 3), "问题二");
assert.equal(questionForAssistantAtIndex(multiTurnMessages, 2), "");
assert.equal(
  questionForAssistantAtIndex(JSON.parse(JSON.stringify(multiTurnMessages)), 1),
  "问题一",
  "persisted messages must retain the original assistant-to-question binding after refresh",
);
assert.deepEqual(latestKbFastAnswerScope(multiTurnMessages), {
  selectedDocumentIds: ["doc-b"],
  selectedCollectionIds: [],
});
assert.deepEqual(latestKbFastAnswerScope([{ role: "assistant", content: "legacy" }]), {
  selectedDocumentIds: [],
  selectedCollectionIds: [],
});

console.log("kb-answer-routing tests passed");

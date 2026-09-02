import { strict as assert } from "node:assert";

import {
  answerModeForQuestion,
  DEEP_HANDOFF_MAX_DOCUMENTS,
  evaluateDeepHandoffScope,
  evaluateFastReferencedFileEligibility,
  fastReferencedFileBlockingMessage,
  isExplicitEvidenceOnlyQuestion,
  kbAnswerActionsForStatus,
  kbFastAnswerFromDataPart,
  kbFastAnswerFromMessage,
  latestKbFastAnswerScope,
  normalizeKbFastAnswerStatus,
  questionForAssistantAtIndex,
  requestScopeForFastAnswer,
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

assert.equal(DEEP_HANDOFF_MAX_DOCUMENTS, 5);
for (const count of [0, 1, 5]) {
  const selectedDocumentIds = Array.from({ length: count }, (_, index) => `doc-${index + 1}`);
  assert.deepEqual(evaluateDeepHandoffScope({
    selectedDocumentIds,
    selectedCollectionIds: [],
  }), {
    eligible: true,
    requiresSelection: false,
    unavailableIds: [],
    selectedDocumentIds,
    overLimitCount: 0,
  });
}
const sixDocumentIds = Array.from({ length: 6 }, (_, index) => `doc-${index + 1}`);
assert.deepEqual(evaluateDeepHandoffScope({
  selectedDocumentIds: sixDocumentIds,
  selectedCollectionIds: [],
}), {
  eligible: false,
  requiresSelection: true,
  unavailableIds: [],
  selectedDocumentIds: sixDocumentIds,
  overLimitCount: 1,
}, "a six-document Deep scope must remain intact and require explicit user selection");
assert.deepEqual(evaluateDeepHandoffScope({
  selectedDocumentIds: ["doc-a", "doc-b"],
  selectedCollectionIds: [],
}, ["doc-a"]), {
  eligible: false,
  requiresSelection: true,
  unavailableIds: ["doc-b"],
  selectedDocumentIds: ["doc-a", "doc-b"],
  overLimitCount: 0,
});
assert.deepEqual(evaluateDeepHandoffScope({
  selectedDocumentIds: [],
  selectedCollectionIds: ["collection-a"],
}), {
  eligible: true,
  requiresSelection: false,
  unavailableIds: [],
  selectedDocumentIds: [],
  overLimitCount: 0,
}, "a collection-only Fast scope is handed to the new Agent turn unchanged");

assert.deepEqual(evaluateFastReferencedFileEligibility([]), {
  eligible: true,
  blockingReasons: [],
  selectedDocumentIds: [],
});
assert.deepEqual(evaluateFastReferencedFileEligibility([
  {
    fileId: "file-a",
    documentId: "doc-a",
    displayName: "已索引资料.pdf",
    isSearchable: true,
    storageStatus: "available",
  },
  {
    fileId: "file-b",
    documentId: "doc-a",
    displayName: "同文档别名.pdf",
    isSearchable: true,
    storageStatus: "available",
  },
]), {
  eligible: true,
  blockingReasons: [],
  selectedDocumentIds: ["doc-a"],
});
const blockedFastScope = evaluateFastReferencedFileEligibility([
  {
    fileId: "opaque-file-id-missing",
    documentId: "doc-missing",
    displayName: "本地原件缺失.pdf",
    isSearchable: true,
    storageStatus: "missing",
  },
  {
    fileId: "opaque-file-id-no-document",
    displayName: "尚未入库.pdf",
    isSearchable: false,
    storageStatus: "available",
  },
  {
    fileId: "opaque-file-id-unindexed",
    documentId: "doc-unindexed",
    displayName: "等待索引.pdf",
    isSearchable: false,
    storageStatus: "available",
  },
  {
    fileId: "opaque-file-id-fourth",
    documentId: "doc-fourth",
    displayName: "第四份.pdf",
    isSearchable: false,
    storageStatus: "available",
  },
]);
assert.equal(blockedFastScope.eligible, false);
assert.deepEqual(blockedFastScope.selectedDocumentIds, []);
assert.deepEqual(blockedFastScope.blockingReasons.map((reason) => reason.code), [
  "storage_missing",
  "document_identity_missing",
  "not_searchable",
  "not_searchable",
]);
const blockingMessage = fastReferencedFileBlockingMessage(blockedFastScope) || "";
assert.match(blockingMessage, /共有4份资料/);
assert.match(blockingMessage, /本地原件缺失\.pdf/);
assert.match(blockingMessage, /尚未入库\.pdf/);
assert.match(blockingMessage, /等待索引\.pdf/);
assert.doesNotMatch(blockingMessage, /第四份\.pdf/);
assert.doesNotMatch(blockingMessage, /opaque-file-id/);

const persistedAnswer = {
  status: "source_conflict" as const,
  rawStatus: "source_conflict",
  answerMode: "fast_answer" as const,
  selectedDocumentIds: ["doc-old-a", "doc-old-b"],
  selectedCollectionIds: ["collection-old"],
};
const restoredScope = requestScopeForFastAnswer(persistedAnswer);
assert.deepEqual(restoredScope, {
  selectedDocumentIds: ["doc-old-a", "doc-old-b"],
  selectedCollectionIds: ["collection-old"],
});
restoredScope.selectedDocumentIds.push("doc-current");
assert.deepEqual(persistedAnswer.selectedDocumentIds, ["doc-old-a", "doc-old-b"]);

console.log("kb-answer-routing tests passed");

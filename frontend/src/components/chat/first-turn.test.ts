import assert from "node:assert/strict";

import type { ChatSession } from "@/lib/api";
import {
  beginFirstTurnHandoff,
  completeAcceptedFirstTurn,
  deriveFirstTurnTitle,
  isAcceptedFirstTurnResponse,
  newTaskFirstTurnAnswerMode,
  parsePendingFirstTurn,
  PENDING_FIRST_TURN_CONTRACT_VERSION,
  pendingFastAnswerRequestBody,
  pendingFirstTurnRequestBody,
  pendingFirstTurnStorageKey,
  persistFirstTurnAndNavigate,
  readPendingFirstTurn,
  removePendingFirstTurn,
  resolvePendingFirstTurnTransport,
  stableUniqueScopeIds,
  writePendingFirstTurn,
  type PendingFirstTurn,
} from "./first-turn";

const DOC_A = "d308042b-b0b6-4489-a514-9ede39ad02a5";
const DOC_B = "1f91d15d-9419-42cc-840c-e66d67207401";
const COLLECTION_A = "4d268cd8-9c86-4212-90c5-d5907c7c8101";

const pending: PendingFirstTurn = {
  submissionId: "submission-1",
  content: "请分析附件",
  requestedSkillId: "skill-1",
  files: [{ fileId: "upload-1", displayName: "病例.pdf" }],
  referencedFiles: [
    { fileId: "upload-1", displayName: "重复.pdf" },
    { fileId: "reference-1", displayName: "指南.pdf" },
  ],
};

const values = new Map<string, string>();
const storage = {
  getItem: (key: string) => values.get(key) ?? null,
  setItem: (key: string, value: string) => {
    values.set(key, value);
  },
  removeItem: (key: string) => {
    values.delete(key);
  },
};

writePendingFirstTurn(storage, "session-1", pending);
assert.deepEqual(readPendingFirstTurn(storage, "session-1"), pending);
removePendingFirstTurn(storage, "session-1");
assert.equal(values.has(pendingFirstTurnStorageKey("session-1")), false);
assert.equal(parsePendingFirstTurn("{invalid"), null);
assert.equal(parsePendingFirstTurn(JSON.stringify({ submissionId: "x" })), null);
const deepPending: PendingFirstTurn = {
  submissionId: "deep-submission-1",
  content: "原问题",
  answerMode: "deep_agent",
  files: [],
  referencedFiles: [{ fileId: "file-1", displayName: "指南.pdf", documentId: "doc-1" }],
  selectedCollectionIds: [COLLECTION_A, COLLECTION_A],
};
assert.deepEqual(parsePendingFirstTurn(JSON.stringify(deepPending)), deepPending);
assert.deepEqual(
  parsePendingFirstTurn(JSON.stringify({ ...deepPending, answerMode: "fast_answer" })),
  { ...deepPending, answerMode: "fast_answer" },
);
assert.deepEqual(pendingFirstTurnRequestBody(deepPending), {
  content: "原问题",
  client_message_id: "deep-submission-1",
  referenced_file_ids: ["file-1"],
  selected_collection_ids: [COLLECTION_A],
});
assert.equal(JSON.stringify(pendingFirstTurnRequestBody(deepPending)).includes("receipt"), false);
assert.equal(JSON.stringify(pendingFirstTurnRequestBody(deepPending)).includes("grounding"), false);
assert.equal(JSON.stringify(pendingFirstTurnRequestBody(deepPending)).includes("citation"), false);

const fastPending: PendingFirstTurn = {
  contractVersion: PENDING_FIRST_TURN_CONTRACT_VERSION,
  submissionId: "first-fast",
  content: "消化性溃疡的推荐疗程通常是多少？",
  answerMode: "fast_answer",
  selectedDocumentIds: [DOC_A, DOC_A, DOC_B],
  selectedCollectionIds: [],
  files: [],
  referencedFiles: [
    { fileId: "file-a", displayName: "指南A.pdf", documentId: DOC_A },
    { fileId: "file-b", displayName: "指南B.pdf", documentId: DOC_B },
  ],
};
const dedupedDocuments = stableUniqueScopeIds(fastPending.selectedDocumentIds!);
assert.deepEqual(dedupedDocuments, [DOC_A, DOC_B]);
assert.deepEqual(stableUniqueScopeIds(["", ` ${DOC_A} `, DOC_A]), [DOC_A]);
assert.equal(
  stableUniqueScopeIds(Array.from({ length: 105 }, (_, index) => `doc-${index}`)).length,
  100,
);
const fastPlan = resolvePendingFirstTurnTransport({
  pending: { ...fastPending, selectedDocumentIds: dedupedDocuments },
  sessionId: "session-fast",
  fastEnabled: true,
  documentInteractionMode: "none",
  selectedDocumentIds: dedupedDocuments,
  selectedCollectionIds: [],
});
assert.equal(fastPlan.transport, "fast_answer");
assert.equal(fastPlan.endpointSuffix, "fast-answer");
assert.deepEqual(fastPlan.requestBody, {
  question: "消化性溃疡的推荐疗程通常是多少？",
  client_message_id: "first-fast",
  session_id: "session-fast",
  selected_document_ids: [DOC_A, DOC_B],
  selected_collection_ids: [],
  recent_context: [],
  answer_mode: "fast_answer",
});
assert.equal("content" in fastPlan.requestBody, false);
assert.equal("referenced_file_ids" in fastPlan.requestBody, false);

const evidencePlan = resolvePendingFirstTurnTransport({
  pending: {
    ...fastPending,
    answerMode: "evidence_first",
    selectedDocumentIds: [DOC_A],
    referencedFiles: [{ fileId: "file-a", displayName: "指南A.pdf", documentId: DOC_A }],
  },
  sessionId: "session-evidence",
  fastEnabled: true,
  documentInteractionMode: "none",
  selectedDocumentIds: [DOC_A],
  selectedCollectionIds: [],
});
assert.equal(evidencePlan.endpointSuffix, "fast-answer");
assert.equal(evidencePlan.requestBody.answer_mode, "evidence_first");
assert.equal(newTaskFirstTurnAnswerMode({ question: "普通问题", fastEnabled: true }), "deep_agent");
assert.equal(
  newTaskFirstTurnAnswerMode({ question: "不要总结，只给出相关原文和出处", fastEnabled: true }),
  "deep_agent",
);
assert.equal(newTaskFirstTurnAnswerMode({ question: "普通问题", fastEnabled: false }), "deep_agent");
assert.equal(
  newTaskFirstTurnAnswerMode({ question: "普通问题", fastEnabled: true, requestedSkillId: "skill-1" }),
  "deep_agent",
);

function messagesPlan(overrides: Partial<PendingFirstTurn>, fastEnabled = true) {
  const candidate: PendingFirstTurn = {
    ...fastPending,
    selectedDocumentIds: [DOC_A],
    referencedFiles: [{ fileId: "file-a", displayName: "指南A.pdf", documentId: DOC_A }],
    ...overrides,
  };
  return resolvePendingFirstTurnTransport({
    pending: candidate,
    sessionId: "session-messages",
    fastEnabled,
    documentInteractionMode: "none",
    selectedDocumentIds: candidate.selectedDocumentIds ?? [],
    selectedCollectionIds: candidate.selectedCollectionIds ?? [],
  });
}

for (const plan of [
  messagesPlan({ answerMode: "deep_agent" }),
  messagesPlan({ requestedSkillId: "skill-1" }),
  messagesPlan({ requestedSkillId: "skill-1", requestedSkillVersionId: "version-1" }),
  messagesPlan({ requestedSkillVersionId: "orphan-version" }),
  messagesPlan({ files: [{ fileId: "upload-1", displayName: "上传.pdf" }] }),
  messagesPlan({ referencedFiles: [{ fileId: "file-a", displayName: "指南A.pdf" }] }),
  messagesPlan({}, false),
  messagesPlan({ contractVersion: undefined }),
  messagesPlan({ selectedDocumentIds: undefined }),
  messagesPlan({ selectedDocumentIds: ["file-a"] }),
]) {
  assert.equal(plan.transport, "messages");
  assert.equal(plan.endpointSuffix, "messages");
  assert.equal("content" in plan.requestBody, true);
  assert.equal("question" in plan.requestBody, false);
}

const documentModePlan = resolvePendingFirstTurnTransport({
  pending: fastPending,
  sessionId: "session-document-mode",
  fastEnabled: true,
  documentInteractionMode: "multi_document_qa",
  selectedDocumentIds: fastPending.selectedDocumentIds!,
  selectedCollectionIds: [],
});
assert.equal(documentModePlan.transport, "messages");

const wholeKbPlan = resolvePendingFirstTurnTransport({
  pending: {
    ...fastPending,
    selectedDocumentIds: [],
    selectedCollectionIds: [],
    referencedFiles: [],
  },
  sessionId: "session-whole-kb",
  fastEnabled: true,
  documentInteractionMode: "none",
  selectedDocumentIds: [],
  selectedCollectionIds: [],
});
assert.equal(wholeKbPlan.transport, "fast_answer");
assert.deepEqual(wholeKbPlan.requestBody.selected_document_ids, []);

assert.deepEqual(pendingFastAnswerRequestBody({
  pending: fastPending,
  sessionId: "session-fast",
  answerMode: "fast_answer",
  selectedDocumentIds: [DOC_A, DOC_B],
  selectedCollectionIds: [COLLECTION_A],
}), {
  question: fastPending.content,
  client_message_id: fastPending.submissionId,
  session_id: "session-fast",
  selected_document_ids: [DOC_A, DOC_B],
  selected_collection_ids: [COLLECTION_A],
  recent_context: [],
  answer_mode: "fast_answer",
});
assert.deepEqual(parsePendingFirstTurn(JSON.stringify(fastPending)), fastPending);

assert.deepEqual(pendingFirstTurnRequestBody(pending), {
  content: "请分析附件",
  client_message_id: "submission-1",
  requested_skill_id: "skill-1",
  file_ids: ["upload-1"],
  referenced_file_ids: ["reference-1"],
});
assert.equal(deriveFirstTurnTitle("  一段   很长的任务需求  ", [], []), "一段 很长的任务需求");
assert.equal(
  deriveFirstTurnTitle("", [{ fileId: "1", displayName: "病例.pdf" }], []),
  "病例.pdf",
);
assert.equal(
  deriveFirstTurnTitle("", [], [{ fileId: "2", displayName: "指南.pdf" }]),
  "指南.pdf",
);
assert.equal(isAcceptedFirstTurnResponse({ ok: true }), true);
assert.equal(isAcceptedFirstTurnResponse({ ok: false }), false);
let invalidationCount = 0;
assert.equal(
  completeAcceptedFirstTurn({ ok: false }, pending, () => {
    invalidationCount += 1;
  }),
  pending,
);
assert.equal(invalidationCount, 0);
assert.equal(
  completeAcceptedFirstTurn({ ok: true }, pending, () => {
    invalidationCount += 1;
  }),
  null,
);
assert.equal(invalidationCount, 1);

writePendingFirstTurn(storage, "retry-session", deepPending);
assert.equal(
  completeAcceptedFirstTurn({ ok: false }, deepPending, () => {
    removePendingFirstTurn(storage, "retry-session");
  }),
  deepPending,
);
assert.deepEqual(
  readPendingFirstTurn(storage, "retry-session"),
  deepPending,
  "a failed first send must remain recoverable with the same client_message_id after refresh",
);
assert.equal(
  completeAcceptedFirstTurn({ ok: true }, deepPending, () => {
    removePendingFirstTurn(storage, "retry-session");
  }),
  null,
);
assert.equal(
  readPendingFirstTurn(storage, "retry-session"),
  null,
  "an accepted handoff must not replay after refresh",
);

function session(id: string): ChatSession {
  return {
    session_id: id,
    title: "任务",
    user_id: "user-1",
    status: "active",
    message_count: 0,
    created_at: "2026-07-25T00:00:00Z",
    updated_at: "2026-07-25T00:00:00Z",
  };
}

async function main() {
  const lock = { current: false };
  let createCount = 0;
  let resolveCreate: (value: ChatSession) => void = () => {
    throw new Error("create promise was not initialized");
  };
  const createOptions: Array<{ title: string; model_name?: string; session_type: "chat" }> = [];
  const createSession = (options: { title: string; model_name?: string; session_type: "chat" }) => {
    createOptions.push(options);
    createCount += 1;
    return new Promise<ChatSession>((resolve) => {
      resolveCreate = resolve;
    });
  };

  const first = beginFirstTurnHandoff({
    lock,
    existingHandoff: null,
    pending,
    title: "请分析附件",
    modelName: "model-1",
    createSession,
  });
  const second = await beginFirstTurnHandoff({
    lock,
    existingHandoff: null,
    pending,
    title: "请分析附件",
    modelName: "model-1",
    createSession,
  });
  assert.equal(second, null);
  assert.equal(createCount, 1);
  resolveCreate(session("session-created"));
  const handoff = await first;
  assert.equal(handoff?.sessionId, "session-created");
  assert.equal(lock.current, true);
  assert.deepEqual(createOptions, [{
    title: "请分析附件",
    model_name: "model-1",
    session_type: "chat",
  }]);

  const navigations: string[] = [];
  assert.throws(() => persistFirstTurnAndNavigate({
    handoff: handoff!,
    storage: {
      setItem: () => {
        throw new Error("storage unavailable");
      },
    },
    navigate: (href) => navigations.push(href),
  }));
  assert.equal(navigations.length, 0);

  persistFirstTurnAndNavigate({
    handoff: handoff!,
    storage,
    navigate: (href) => navigations.push(href),
  });
  assert.deepEqual(navigations, ["/chat/session-created"]);
  assert.deepEqual(readPendingFirstTurn(storage, "session-created"), pending);

  const failureLock = { current: false };
  await assert.rejects(() => beginFirstTurnHandoff({
    lock: failureLock,
    existingHandoff: null,
    pending,
    title: "任务",
    createSession: async () => {
      throw new Error("create failed");
    },
  }));
  assert.equal(failureLock.current, false);

  console.log("first-turn handoff tests passed");
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});

// Material identity is sent as composer_record metadata (#1319), never in the message text.
const materialPending: PendingFirstTurn = { ...pending, composerSkillMode: 'prepare', composerIntent: 'material_task',
  materialRecord: { encounterId: 'LOCAL_ONLY_ENCOUNTER', versionId: 'LOCAL_ONLY_VERSION', label: '已选病历' } };
assert.deepEqual(parsePendingFirstTurn(JSON.stringify(materialPending))?.materialRecord, materialPending.materialRecord);
const materialRequest = pendingFirstTurnRequestBody(materialPending);
assert.equal(materialRequest.composer_intent, 'material_task');
assert.equal(materialRequest.composer_skill_mode, 'prepare');
assert.deepEqual(materialRequest.composer_record, { encounter_id: 'LOCAL_ONLY_ENCOUNTER', version_id: 'LOCAL_ONLY_VERSION', label: '已选病历' });
assert.equal(String(materialRequest.content).includes('LOCAL_ONLY'), false);

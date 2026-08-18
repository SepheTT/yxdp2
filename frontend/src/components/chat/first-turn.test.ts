import assert from "node:assert/strict";

import type { ChatSession } from "@/lib/api";
import {
  beginFirstTurnHandoff,
  completeAcceptedFirstTurn,
  deriveFirstTurnTitle,
  isAcceptedFirstTurnResponse,
  parsePendingFirstTurn,
  pendingFirstTurnRequestBody,
  pendingFirstTurnStorageKey,
  persistFirstTurnAndNavigate,
  readPendingFirstTurn,
  removePendingFirstTurn,
  writePendingFirstTurn,
  type PendingFirstTurn,
} from "./first-turn";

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
  const createSession = () => {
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

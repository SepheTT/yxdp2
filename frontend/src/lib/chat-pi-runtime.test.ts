import assert from "node:assert/strict";

import {
  ApiRequestError,
  chatRuntimeErrorMessage,
  clearChatMessages,
  clearChatSessions,
  deleteChatSession,
  isResidualLegacyOrdinarySession,
  listChatModels,
  requestChatModelReference,
} from "./api";

type Call = { url: string; init: RequestInit };
const calls: Call[] = [];
const responses: Array<{ status: number; body?: unknown }> = [
  {
    status: 200,
    body: {
      runtime_kind: "pi_v1",
      selection_locked: true,
      models: [{ id: "agent-model", name: "Agent", default: true }],
    },
  },
  {
    status: 202,
    body: { operation_id: "reset-1", action: "reset", state: "accepted", status_url: "/status/reset-1" },
  },
  {
    status: 202,
    body: { operation_id: "delete-1", action: "delete", state: "accepted", status_url: "/status/delete-1" },
  },
  {
    status: 200,
    body: {
      accepted_count: 2,
      deleted_count: 1,
      pending_count: 1,
      operations: [{ session_id: "pi-session", operation_id: "delete-1" }],
    },
  },
  {
    status: 503,
    body: { detail: "agent_default_runtime_not_ready" },
  },
];

const originalFetch = globalThis.fetch;
globalThis.fetch = (async (input: string | URL | Request, init: RequestInit = {}) => {
  const response = responses.shift();
  if (!response) throw new Error("unexpected fetch");
  calls.push({ url: String(input), init });
  return new Response(
    response.body === undefined ? null : JSON.stringify(response.body),
    {
      status: response.status,
      headers: response.body === undefined ? undefined : { "content-type": "application/json" },
    },
  );
}) as typeof fetch;

async function main() {
  try {
    assert.equal(isResidualLegacyOrdinarySession({
      runtime_kind: "legacy",
      session_type: "chat",
      pinned_skill_id: null,
      document_context_json: null,
    }), true);
    assert.equal(isResidualLegacyOrdinarySession({
      runtime_kind: "legacy",
      session_type: "pinned_skill",
      pinned_skill_id: "skill-1",
      document_context_json: null,
    }), false);
    assert.equal(isResidualLegacyOrdinarySession({
      runtime_kind: "legacy",
      session_type: "chat",
      pinned_skill_id: null,
      document_context_json: "{}",
    }), false);

    const catalog = await listChatModels({ sessionId: "pi session" });
    assert.equal(catalog.runtime_kind, "pi_v1");
    assert.equal(catalog.selection_locked, true);
    assert.equal(calls[0]?.url.endsWith("/chat/models?session_id=pi%20session"), true);

    const reset = await clearChatMessages("pi-session", undefined, "stable-reset-key");
    assert.equal(reset?.operation_id, "reset-1");
    assert.equal(new Headers(calls[1]?.init.headers).get("Idempotency-Key"), "stable-reset-key");

    const deleted = await deleteChatSession("pi-session", "stable-delete-key");
    assert.equal(deleted?.operation_id, "delete-1");
    assert.equal(new Headers(calls[2]?.init.headers).get("Idempotency-Key"), "stable-delete-key");

    const bulk = await clearChatSessions("stable-bulk-key");
    assert.equal(bulk.pending_count, 1);
    assert.equal(new Headers(calls[3]?.init.headers).get("Idempotency-Key"), "stable-bulk-key");

    await assert.rejects(
      () => listChatModels(),
      (error: unknown) => {
        assert.ok(error instanceof ApiRequestError);
        assert.equal(error.status, 503);
        assert.equal(chatRuntimeErrorMessage(error), "Agent Runtime 尚未就绪");
        return true;
      },
    );
    assert.equal(calls[4]?.url.endsWith("/chat/models"), true);
    assert.equal(responses.length, 0);
    responses.push({ status: 200, body: { message_id: "reference", state: "complete" } });
    const reference = await requestChatModelReference("session / one", "source / one");
    assert.equal(reference.state, "complete");
    assert.equal(calls[5]?.url.endsWith("/chat/sessions/session%20%2F%20one/messages/source%20%2F%20one/model-reference"), true);
    assert.equal(calls[5]?.init.method, "POST");
    assert.equal(calls[5]?.init.body, undefined); // The server reads the bound question.
    assert.equal(responses.length, 0);
    console.log("Pi Chat runtime API tests passed");
  } finally {
    globalThis.fetch = originalFetch;
  }
}

main().catch((error) => {
  console.error(error);
  process.exitCode = 1;
});

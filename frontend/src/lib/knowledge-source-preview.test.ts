/**
 * Run with: npx tsx src/lib/knowledge-source-preview.test.ts
 */
import assert from "node:assert/strict";
import { API_BASE, ApiRequestError } from "./api";
import {
  chatKnowledgeSourceOwner,
  downloadKnowledgeSource,
  fetchKnowledgeSourceMeta,
  generalRunKnowledgeSourceOwner,
  knowledgeSourceDownloadUrl,
  knowledgeSourceErrorText,
  runSkillResultKnowledgeSourceOwner,
  skillRunKnowledgeSourceOwner,
  SOURCE_LOAD_FAILED_TEXT,
  SOURCE_UNAVAILABLE_TEXT,
} from "./knowledge-source-preview";

let passed = 0;
let failed = 0;

async function test(name: string, fn: () => void | Promise<void>) {
  try {
    await fn();
    console.log(`  ✓ ${name}`);
    passed++;
  } catch (error) {
    console.error(`  ✗ ${name}`);
    console.error(`    ${error}`);
    failed++;
  }
}

/** A fetch stand-in that records every call and answers with one fixed response. */
function mockFetchOnce(response: { ok: boolean; status: number; statusText?: string; body?: unknown }) {
  const calls: Array<{ url: string; init?: RequestInit }> = [];
  const originalFetch = globalThis.fetch;
  globalThis.fetch = (async (url: string, init?: RequestInit) => {
    calls.push({ url, init });
    return {
      ok: response.ok,
      status: response.status,
      statusText: response.statusText ?? "",
      json: async () => response.body ?? {},
    } as Response;
  }) as typeof fetch;
  return {
    calls,
    restore: () => {
      globalThis.fetch = originalFetch;
    },
  };
}

console.log("knowledge-source-preview tests:");

async function run() {
  // ─── owner builders: invalid / missing input ────────────────────────

  await test("chatKnowledgeSourceOwner rejects a missing session id", () => {
    assert.equal(chatKnowledgeSourceOwner(undefined, "msg-1"), null);
  });

  await test("chatKnowledgeSourceOwner rejects a missing message id", () => {
    assert.equal(chatKnowledgeSourceOwner("session-1", undefined), null);
  });

  await test("chatKnowledgeSourceOwner rejects whitespace-only ids", () => {
    assert.equal(chatKnowledgeSourceOwner("   ", "  "), null);
  });

  await test("chatKnowledgeSourceOwner rejects non-string ids", () => {
    assert.equal(chatKnowledgeSourceOwner(123, { id: "msg-1" }), null);
  });

  await test("chatKnowledgeSourceOwner trims and accepts well-formed ids", () => {
    assert.deepEqual(chatKnowledgeSourceOwner(" session-1 ", " msg-1 "), {
      runtime: "chat",
      sessionId: "session-1",
      messageId: "msg-1",
    });
  });

  await test("generalRunKnowledgeSourceOwner rejects a missing run id", () => {
    assert.equal(generalRunKnowledgeSourceOwner(undefined), null);
    assert.equal(generalRunKnowledgeSourceOwner(""), null);
    assert.equal(generalRunKnowledgeSourceOwner(null), null);
  });

  await test("generalRunKnowledgeSourceOwner accepts a well-formed run id", () => {
    assert.deepEqual(generalRunKnowledgeSourceOwner("run-1"), {
      runtime: "general_run",
      runId: "run-1",
    });
  });

  await test("skillRunKnowledgeSourceOwner rejects a missing run id", () => {
    assert.equal(skillRunKnowledgeSourceOwner(undefined), null);
  });

  await test("skillRunKnowledgeSourceOwner accepts a well-formed run id", () => {
    assert.deepEqual(skillRunKnowledgeSourceOwner("run-2"), {
      runtime: "skill_run",
      runId: "run-2",
    });
  });

  // ─── runSkill result: child-run vs own-run selection ────────────────

  await test("runSkillResultKnowledgeSourceOwner is null for a missing result", () => {
    assert.equal(runSkillResultKnowledgeSourceOwner(null), null);
    assert.equal(runSkillResultKnowledgeSourceOwner(undefined), null);
  });

  await test("runSkillResultKnowledgeSourceOwner is null when neither id is present", () => {
    assert.equal(runSkillResultKnowledgeSourceOwner({}), null);
    assert.equal(runSkillResultKnowledgeSourceOwner({ trace: { terminal_result: null } }), null);
  });

  await test("runSkillResultKnowledgeSourceOwner falls back to the result's own run id", () => {
    assert.deepEqual(runSkillResultKnowledgeSourceOwner({ run_id: "run-1" }), {
      runtime: "general_run",
      runId: "run-1",
    });
  });

  await test("runSkillResultKnowledgeSourceOwner prefers a named child run id", () => {
    const result = {
      run_id: "run-1",
      trace: { terminal_result: { child_run_id: "child-1" } },
    };
    assert.deepEqual(runSkillResultKnowledgeSourceOwner(result), {
      runtime: "general_run",
      runId: "child-1",
    });
  });

  await test("runSkillResultKnowledgeSourceOwner falls back when the child run id is blank", () => {
    const result = {
      run_id: "run-1",
      trace: { terminal_result: { child_run_id: "   " } },
    };
    assert.deepEqual(runSkillResultKnowledgeSourceOwner(result), {
      runtime: "general_run",
      runId: "run-1",
    });
  });

  await test("runSkillResultKnowledgeSourceOwner uses the child id alone when the run id is absent", () => {
    const result = { trace: { terminal_result: { child_run_id: "child-1" } } };
    assert.deepEqual(runSkillResultKnowledgeSourceOwner(result), {
      runtime: "general_run",
      runId: "child-1",
    });
  });

  // ─── knowledgeSourceDownloadUrl: exact endpoint per owner (pure) ────

  await test("knowledgeSourceDownloadUrl dispatches to the chat endpoint", () => {
    const owner = chatKnowledgeSourceOwner("session-1", "msg-1")!;
    assert.equal(
      knowledgeSourceDownloadUrl(owner, "src-1"),
      `${API_BASE}/chat/sessions/session-1/messages/msg-1/knowledge-sources/src-1/download`,
    );
  });

  await test("knowledgeSourceDownloadUrl dispatches to the general-run endpoint", () => {
    const owner = generalRunKnowledgeSourceOwner("run-1")!;
    assert.equal(
      knowledgeSourceDownloadUrl(owner, "src-1"),
      `${API_BASE}/general-tasks/run-1/knowledge-sources/src-1/download`,
    );
  });

  await test("knowledgeSourceDownloadUrl dispatches to the skill-run endpoint", () => {
    const owner = skillRunKnowledgeSourceOwner("run-2")!;
    assert.equal(
      knowledgeSourceDownloadUrl(owner, "src-1"),
      `${API_BASE}/skill-runs/run-2/knowledge-sources/src-1/download`,
    );
  });

  await test("knowledgeSourceDownloadUrl encodes a source ref that needs escaping", () => {
    const owner = generalRunKnowledgeSourceOwner("run-1")!;
    assert.equal(
      knowledgeSourceDownloadUrl(owner, "a/b c"),
      `${API_BASE}/general-tasks/run-1/knowledge-sources/a%2Fb%20c/download`,
    );
  });

  // ─── fetchKnowledgeSourceMeta: exact endpoint dispatch via mocked fetch ─

  await test("fetchKnowledgeSourceMeta calls the chat meta endpoint for a chat owner", async () => {
    const owner = chatKnowledgeSourceOwner("session-1", "msg-1")!;
    const mock = mockFetchOnce({
      ok: true,
      status: 200,
      body: {
        source_kind: "kb",
        source_id: "src-1",
        original_name: "指南.pdf",
        content_type: "application/pdf",
        preview_supported: "pdf",
        etag: "e1",
      },
    });
    try {
      await fetchKnowledgeSourceMeta(owner, "src-1");
      assert.equal(mock.calls.length, 1);
      assert.equal(
        mock.calls[0].url,
        `${API_BASE}/chat/sessions/session-1/messages/msg-1/knowledge-sources/src-1/meta`,
      );
    } finally {
      mock.restore();
    }
  });

  await test("fetchKnowledgeSourceMeta calls the general-run meta endpoint for a general_run owner", async () => {
    const owner = generalRunKnowledgeSourceOwner("run-1")!;
    const mock = mockFetchOnce({
      ok: true,
      status: 200,
      body: {
        source_kind: "kb",
        source_id: "src-1",
        original_name: "指南.pdf",
        content_type: "application/pdf",
        preview_supported: "download",
        etag: "e1",
      },
    });
    try {
      await fetchKnowledgeSourceMeta(owner, "src-1");
      assert.equal(mock.calls.length, 1);
      assert.equal(
        mock.calls[0].url,
        `${API_BASE}/general-tasks/run-1/knowledge-sources/src-1/meta`,
      );
    } finally {
      mock.restore();
    }
  });

  await test("fetchKnowledgeSourceMeta calls the skill-run meta endpoint for a skill_run owner", async () => {
    const owner = skillRunKnowledgeSourceOwner("run-2")!;
    const mock = mockFetchOnce({
      ok: true,
      status: 200,
      body: {
        source_kind: "kb",
        source_id: "src-1",
        original_name: "指南.pdf",
        content_type: "application/pdf",
        preview_supported: "pdf",
        etag: "e1",
      },
    });
    try {
      await fetchKnowledgeSourceMeta(owner, "src-1");
      assert.equal(mock.calls.length, 1);
      assert.equal(
        mock.calls[0].url,
        `${API_BASE}/skill-runs/run-2/knowledge-sources/src-1/meta`,
      );
    } finally {
      mock.restore();
    }
  });

  // ─── downloadKnowledgeSource: exact endpoint dispatch via mocked fetch ─
  // A non-ok response short-circuits before any DOM (blob/anchor) API is
  // touched, so this exercises the download path's dispatch with no browser
  // globals required.

  await test("downloadKnowledgeSource calls the exact download URL for its owner", async () => {
    const owner = skillRunKnowledgeSourceOwner("run-2")!;
    const mock = mockFetchOnce({ ok: false, status: 404, statusText: "Not Found", body: {} });
    try {
      await assert.rejects(() => downloadKnowledgeSource(owner, "src-1"), ApiRequestError);
      assert.equal(mock.calls.length, 1);
      assert.equal(
        mock.calls[0].url,
        `${API_BASE}/skill-runs/run-2/knowledge-sources/src-1/download`,
      );
    } finally {
      mock.restore();
    }
  });

  // ─── 404 mapping ─────────────────────────────────────────────────────

  await test("knowledgeSourceErrorText maps a 404 to the fixed unavailable copy", () => {
    const error = new ApiRequestError(404, "not found");
    assert.deepEqual(knowledgeSourceErrorText(error), {
      unavailable: true,
      text: SOURCE_UNAVAILABLE_TEXT,
    });
  });

  await test("knowledgeSourceErrorText keeps non-404 errors retryable and user-facing", () => {
    const error = new ApiRequestError(500, "boom");
    const mapped = knowledgeSourceErrorText(error);
    assert.equal(mapped.unavailable, false);
    assert.equal(mapped.text, "操作未完成，请稍后重试。");
    assert.equal(error.status, 500);
    assert.equal(error.detail, "boom", "raw detail stays available for diagnostics, not display");
  });

  await test("knowledgeSourceErrorText falls back to the fixed failure copy for a non-Error", () => {
    assert.deepEqual(knowledgeSourceErrorText("boom"), {
      unavailable: false,
      text: SOURCE_LOAD_FAILED_TEXT,
    });
  });

  await test("fetchKnowledgeSourceMeta's 404 rejection maps to the unavailable copy", async () => {
    const owner = generalRunKnowledgeSourceOwner("run-1")!;
    const mock = mockFetchOnce({ ok: false, status: 404, statusText: "Not Found", body: {} });
    try {
      let mapped: { unavailable: boolean; text: string } | null = null;
      try {
        await fetchKnowledgeSourceMeta(owner, "src-1");
      } catch (error) {
        mapped = knowledgeSourceErrorText(error);
      }
      assert.deepEqual(mapped, { unavailable: true, text: SOURCE_UNAVAILABLE_TEXT });
    } finally {
      mock.restore();
    }
  });

  console.log(`\n${passed} passed, ${failed} failed`);
  process.exit(failed > 0 ? 1 : 0);
}

void run();

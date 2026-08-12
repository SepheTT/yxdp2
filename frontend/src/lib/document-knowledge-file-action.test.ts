/**
 * 资料库文件详情里「文档知识」区的状态→动作映射.
 * Run with: npx tsx src/lib/document-knowledge-file-action.test.ts
 *
 * Every resolver state must map to exactly one action, and none of them may
 * offer a creation action for a document that already exists — that is how a
 * user ends up with two documents for one file.
 *
 * Since the Document IR convergence there is no manual "建立文档知识" step at
 * all: uploading already parses and indexes the file, so the remaining action
 * only opens the optional derivation workspace and must not promise a parse.
 */
import assert from "node:assert/strict";

import {
  DOCUMENT_SOURCE_RUN_POLL_DEADLINE_MS,
  DOCUMENT_SOURCE_RUN_POLL_INTERVAL_MS,
  DOCUMENT_SOURCE_RUN_POLL_MAX_CONSECUTIVE_ERRORS,
  getDocumentKnowledgeFileAction,
  landingTabForCounts,
  resolveDocumentKnowledgeNavigation,
  resolveDocumentSourceRunPendingOutcome,
} from "./document-distillation-workbench";

function run() {
  const create = getDocumentKnowledgeFileAction({ status: "unlinked" });
  assert.equal(create.label, "开始文档整理");
  assert.equal(create.kind, "create");
  assert.equal(create.disabled, false);
  // The primary "建立文档知识" action is gone: it would promise a parse that
  // already happened automatically on upload.
  assert.notEqual(create.label, "建立文档知识");

  // An unlinked file whose canonical ingest has not produced a served version
  // must not offer 整理 at all — there is nothing to derive from yet, and the
  // label has to say what is actually happening.
  const stillParsing = getDocumentKnowledgeFileAction({
    status: "unlinked",
    availability: "processing",
  });
  assert.equal(stillParsing.label, "正在自动解析");
  assert.equal(stillParsing.disabled, true);

  // Deferred is not "processing": nothing is queued, and it must never read as
  // indexed or as merely slow.
  const deferred = getDocumentKnowledgeFileAction({
    status: "unlinked",
    availability: "deferred",
  });
  assert.equal(deferred.label, "索引暂缓");
  assert.equal(deferred.disabled, true);
  assert.ok(deferred.hint && deferred.hint.includes("暂缓"));

  const failedParse = getDocumentKnowledgeFileAction({
    status: "unlinked",
    availability: "failed",
  });
  assert.equal(failedParse.disabled, true);

  // A served document — with or without warnings — can be organised.
  for (const availability of ["ready", "ready_with_warnings"] as const) {
    const usable = getDocumentKnowledgeFileAction({ status: "unlinked", availability });
    assert.equal(usable.kind, "create");
    assert.equal(usable.disabled, false);
  }

  // `ready` is a *binding* proof, not an answerability proof. Opening requires a
  // positive knowledge availability; without one the panel sends the user to the
  // task queue instead of handing them a button that fails on click.
  const readyAvailable = getDocumentKnowledgeFileAction({
    status: "ready",
    knowledgeAvailability: "available",
  });
  assert.equal(readyAvailable.label, "打开文档知识");
  assert.equal(readyAvailable.kind, "open");

  for (const knowledgeAvailability of [undefined, "none", "building"] as const) {
    const gated = getDocumentKnowledgeFileAction({ status: "ready", knowledgeAvailability });
    assert.equal(gated.kind, "inspect", `ready + ${String(knowledgeAvailability)} must not open`);
    assert.equal(gated.label, "查看任务");
  }
  const brokenKnowledge = getDocumentKnowledgeFileAction({
    status: "ready",
    knowledgeAvailability: "failed",
  });
  assert.equal(brokenKnowledge.kind, "inspect");
  assert.equal(brokenKnowledge.href, "/document-distillation?tab=attention");

  assert.equal(
    getDocumentKnowledgeFileAction({ status: "active_run" }).label,
    "查看文档知识处理进度",
  );

  for (const runState of [
    "needs_verification",
    "prepared_no_job",
    "orphaned_job",
    "retryable_failed",
    "enqueue_unknown",
  ]) {
    const recover = getDocumentKnowledgeFileAction({ status: "recoverable_run", runState });
    assert.equal(recover.label, "恢复文档知识处理", runState);
    assert.equal(recover.kind, "recover", runState);
  }
  // A run state the client does not recognise proves nothing about what a retry
  // would do, so it must not offer one.
  for (const runState of [undefined, null, "", "some_new_backend_state"]) {
    const unknown = getDocumentKnowledgeFileAction({ status: "recoverable_run", runState });
    assert.equal(unknown.kind, "inspect", String(runState));
    assert.equal(unknown.label, "查看任务", String(runState));
  }

  // identity-only orphan is an *unproven* identity: the document it points at
  // matched on a content hash plus an authority, never on this file's own
  // binding. Creating would risk a second document and recovering would rebuild
  // a document that was never proven to be this file's, so it fails closed into
  // 核对 like the other unproven states.
  const orphan = getDocumentKnowledgeFileAction({ status: "identity_only_orphan" });
  assert.equal(orphan.kind, "inspect");
  assert.equal(orphan.label, "需要核对关联");
  assert.equal(orphan.href, "/document-distillation");
  assert.notEqual(orphan.label, "建立文档知识");
  assert.notEqual(orphan.label, "开始文档整理");

  for (const status of ["identity_unproven", "ambiguous"] as const) {
    const blocked = getDocumentKnowledgeFileAction({ status });
    assert.equal(blocked.kind, "inspect");
    assert.equal(blocked.href, "/document-distillation");
    assert.ok(blocked.hint && blocked.hint.length > 0, "blocked states must explain why");
  }
  assert.equal(
    getDocumentKnowledgeFileAction({ status: "identity_unproven" }).label,
    "需要核对关联",
  );
  assert.equal(getDocumentKnowledgeFileAction({ status: "ambiguous" }).label, "关联异常");

  // A run that cannot be retried must send the user to read the failure, not
  // offer a recovery button that will 409.
  const terminal = getDocumentKnowledgeFileAction({
    status: "recoverable_run",
    runState: "terminal_not_recoverable",
  });
  assert.equal(terminal.kind, "open");
  assert.equal(terminal.label, "查看文档知识失败原因");

  // A missing source file blocks creation but must still say why.
  const unavailable = getDocumentKnowledgeFileAction({
    status: "unlinked",
    sourceFileAvailable: false,
  });
  assert.equal(unavailable.disabled, true);
  assert.ok(unavailable.hint && unavailable.hint.length > 0);
  // ...but an already-established document stays reachable even if the original
  // file blob is gone: the parsed source lives independently of it.
  assert.equal(
    getDocumentKnowledgeFileAction({
      status: "ready",
      knowledgeAvailability: "available",
      sourceFileAvailable: false,
    }).disabled,
    false,
  );

  // ─── what each action actually *does* ────────────────────────────────
  //
  // The mapping above only decides wording. This decides behaviour, and the two
  // must not drift: a button that says "恢复文档知识处理" has to actually run a
  // recovery. Sending recover down the same path as open makes the label a lie —
  // the run stays stalled and the user is dropped on a page that never advances.

  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      getDocumentKnowledgeFileAction({ status: "ready", knowledgeAvailability: "available" }),
      { status: "ready", documentId: "doc-1" },
    ),
    { kind: "open", documentId: "doc-1" },
  );

  // An exact, retryable run must re-run *that* run. Opening the "建立文档知识"
  // intake dialog here describes creating a document that already exists — the
  // wording the user sees and the request the app sends would not match.
  for (const runState of [
    "needs_verification",
    "prepared_no_job",
    "orphaned_job",
    "retryable_failed",
    "enqueue_unknown",
  ]) {
    assert.deepEqual(
      resolveDocumentKnowledgeNavigation(
        getDocumentKnowledgeFileAction({ status: "recoverable_run", runState }),
        { status: "recoverable_run", documentId: "doc-1", runId: "distill-1", runState },
      ),
      { kind: "retry_run", documentId: "doc-1" },
      runState,
    );
  }

  // No run artefact to retry: recovery rebuilds the 原文 through the file-scoped
  // intake *on the document that already exists*. The document id travels as the
  // value the response has to come back with — it is what makes "recovered" and
  // "created a second one" distinguishable at the call site, which the old shared
  // `intake` outcome could not express.
  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      getDocumentKnowledgeFileAction({ status: "recoverable_run", runState: "no_run_artifact" }),
      {
        status: "recoverable_run",
        documentId: "doc-1",
        runId: null,
        runState: "no_run_artifact",
      },
    ),
    { kind: "recover_file_source", documentId: "doc-1" },
  );
  // An unproven identity never reaches create or recover at all.
  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      getDocumentKnowledgeFileAction({ status: "identity_only_orphan" }),
      { status: "identity_only_orphan", documentId: "doc-1", runId: null, runState: null },
    ),
    { kind: "inspect", href: "/document-distillation" },
  );

  // A whitelisted run state with no run id is not a retry target — the client
  // never invents a run id — and it is not a file-scoped recovery either. Only
  // `no_run_artifact` means "there is nothing to retry"; a retryable state whose
  // run id the projection did not carry describes a run this client cannot
  // address, so posting the file-scoped intake would be asking the backend to
  // decide what the click meant. It fails closed into 核对.
  for (const runState of [
    "needs_verification",
    "prepared_no_job",
    "orphaned_job",
    "retryable_failed",
    "enqueue_unknown",
  ]) {
    assert.deepEqual(
      resolveDocumentKnowledgeNavigation(
        getDocumentKnowledgeFileAction({ status: "recoverable_run", runState }),
        { status: "recoverable_run", documentId: "doc-1", runId: null, runState },
      ),
      { kind: "inspect", href: "/document-distillation" },
      runState,
    );
  }

  // A recover action with nothing to recover onto must not fall back to
  // creation: that is precisely how one file ends up with two documents.
  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      { label: "恢复文档知识处理", kind: "recover", disabled: false },
      { status: "recoverable_run", documentId: null, runId: null, runState: "no_run_artifact" },
    ),
    { kind: "inspect", href: "/document-distillation" },
  );

  // A terminal failure is *not* recoverable: it only opens the document so the
  // user can read why it failed. Routing it to a retry would guarantee a 409.
  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      getDocumentKnowledgeFileAction({
        status: "recoverable_run",
        runState: "terminal_not_recoverable",
      }),
      {
        status: "recoverable_run",
        documentId: "doc-1",
        runId: "distill-1",
        runState: "terminal_not_recoverable",
      },
    ),
    { kind: "open", documentId: "doc-1" },
  );

  // An unknown run state sends nothing at all.
  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      getDocumentKnowledgeFileAction({ status: "recoverable_run", runState: "brand_new_state" }),
      {
        status: "recoverable_run",
        documentId: "doc-1",
        runId: "distill-1",
        runState: "brand_new_state",
      },
    ),
    { kind: "inspect", href: "/document-distillation" },
  );

  // First-time creation is the only outcome allowed to ask the user for
  // metadata, and it is reachable only from a file with no document at all.
  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      getDocumentKnowledgeFileAction({ status: "unlinked" }),
      { status: "unlinked", documentId: null },
    ),
    { kind: "create_metadata" },
  );
  for (const availability of ["ready", "ready_with_warnings"] as const) {
    assert.deepEqual(
      resolveDocumentKnowledgeNavigation(
        getDocumentKnowledgeFileAction({ status: "unlinked", availability }),
        { status: "unlinked", documentId: null },
      ),
      { kind: "create_metadata" },
      availability,
    );
  }
  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      getDocumentKnowledgeFileAction({ status: "identity_unproven" }),
      { status: "identity_unproven", documentId: null },
    ),
    { kind: "inspect", href: "/document-distillation" },
  );
  // open without a document id has nothing to open. `ready` means a document is
  // bound to this file, so offering to create one would be creating a second
  // one; it fails closed into 核对 instead.
  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      getDocumentKnowledgeFileAction({ status: "ready", knowledgeAvailability: "available" }),
      { status: "ready", documentId: null },
    ),
    { kind: "inspect", href: "/document-distillation" },
  );

  // ─── the client pending window ───────────────────────────────────────
  //
  // The read-only references projection never reaches Redis, so a genuinely
  // queued run keeps reading back as `recoverable_run/needs_verification`.
  // Treating that as a stop condition is how one click becomes a stream of
  // duplicate attempts.
  const pending = { documentId: "doc-1", runId: "distill-1" };
  const refs = (overrides: Record<string, unknown> = {}) => ({
    document_knowledge_relationship_status: "recoverable_run",
    document_knowledge_document_id: "doc-1",
    document_knowledge_run_id: "distill-1",
    document_knowledge_run_state: "needs_verification",
    ...overrides,
  });

  assert.deepEqual(
    resolveDocumentSourceRunPendingOutcome(pending, refs()),
    { stop: false },
    "needs_verification is the normal waiting state, not a terminal one",
  );
  assert.deepEqual(
    resolveDocumentSourceRunPendingOutcome(
      pending,
      refs({
        document_knowledge_relationship_status: "ready",
        document_knowledge_run_id: null,
        document_knowledge_run_state: null,
      }),
    ),
    { stop: true, reason: "ready" },
  );
  for (const runState of ["retryable_failed", "orphaned_job", "prepared_no_job", "enqueue_unknown"]) {
    assert.deepEqual(
      resolveDocumentSourceRunPendingOutcome(pending, refs({ document_knowledge_run_state: runState })),
      { stop: true, reason: "recoverable" },
      runState,
    );
  }
  assert.deepEqual(
    resolveDocumentSourceRunPendingOutcome(
      pending,
      refs({ document_knowledge_run_state: "terminal_not_recoverable" }),
    ),
    { stop: true, reason: "terminal" },
  );
  for (const drift of [
    { document_knowledge_run_id: null },
    { document_knowledge_run_id: "another-run" },
    { document_knowledge_document_id: "doc-2" },
    { document_knowledge_relationship_status: "ambiguous" },
    { document_knowledge_relationship_status: "identity_unproven" },
  ]) {
    const outcome = resolveDocumentSourceRunPendingOutcome(pending, refs(drift));
    assert.equal(outcome.stop, true, JSON.stringify(drift));
    assert.equal(
      outcome.stop && outcome.reason,
      "identity_changed",
      `${JSON.stringify(drift)} must never be acted on automatically`,
    );
  }
  const missing = resolveDocumentSourceRunPendingOutcome(pending, null);
  assert.equal(missing.stop, true);

  // The frozen pending-window parameters.
  assert.equal(DOCUMENT_SOURCE_RUN_POLL_INTERVAL_MS, 5000);
  assert.equal(DOCUMENT_SOURCE_RUN_POLL_DEADLINE_MS, 30 * 60 * 1000);
  assert.equal(DOCUMENT_SOURCE_RUN_POLL_MAX_CONSECUTIVE_ERRORS, 3);


  // ─── 活动计数与点击落点必须一致 ────────────────────────────────────
  //
  // The chip counts every unfinished task, so a fixed `tab=running` link showed
  // an empty table whenever the outstanding work was review or attention — the
  // number invited a click that led nowhere.
  assert.equal(
    landingTabForCounts({ running_count: 2, review_pending_count: 1, attention_count: 1 }),
    "running",
  );
  assert.equal(
    landingTabForCounts({ running_count: 0, review_pending_count: 3, attention_count: 1 }),
    "review",
    "with no running work the chip must land on 等待审核, not an empty 进行中",
  );
  assert.equal(
    landingTabForCounts({ running_count: 0, review_pending_count: 0, attention_count: 2 }),
    "attention",
  );
  assert.equal(landingTabForCounts(null), "running");
  assert.equal(landingTabForCounts({}), "running");

  console.log("document knowledge file action mapping: passed");
}

run();

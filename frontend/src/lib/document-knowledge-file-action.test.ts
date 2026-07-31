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
  getDocumentKnowledgeFileAction,
  landingTabForCounts,
  resolveDocumentKnowledgeNavigation,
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

  assert.equal(
    getDocumentKnowledgeFileAction({ status: "recoverable_run" }).label,
    "恢复文档知识处理",
  );
  assert.equal(getDocumentKnowledgeFileAction({ status: "recoverable_run" }).kind, "recover");

  // identity-only orphan still recovers onto the existing document, so it must
  // not be worded as creating something new.
  const orphan = getDocumentKnowledgeFileAction({ status: "identity_only_orphan" });
  assert.equal(orphan.kind, "recover");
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
      "doc-1",
    ),
    { kind: "open", documentId: "doc-1" },
  );

  // Recovery must reach the intake endpoint even though a document already
  // exists — that is the whole point of the state.
  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      getDocumentKnowledgeFileAction({ status: "recoverable_run" }),
      "doc-1",
    ),
    { kind: "intake" },
    "recoverable_run must run a recovery, not merely navigate",
  );
  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      getDocumentKnowledgeFileAction({ status: "identity_only_orphan" }),
      "doc-1",
    ),
    { kind: "intake" },
  );

  // A terminal failure is *not* recoverable: it only opens the document so the
  // user can read why it failed. Routing it to intake would guarantee a 409.
  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      getDocumentKnowledgeFileAction({
        status: "recoverable_run",
        runState: "terminal_not_recoverable",
      }),
      "doc-1",
    ),
    { kind: "open", documentId: "doc-1" },
  );

  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      getDocumentKnowledgeFileAction({ status: "unlinked" }),
      null,
    ),
    { kind: "intake" },
  );
  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      getDocumentKnowledgeFileAction({ status: "identity_unproven" }),
      null,
    ),
    { kind: "inspect", href: "/document-distillation" },
  );
  // open without a document id has nothing to open; fall back to intake.
  assert.deepEqual(
    resolveDocumentKnowledgeNavigation(
      getDocumentKnowledgeFileAction({ status: "ready", knowledgeAvailability: "available" }),
      null,
    ),
    { kind: "intake" },
  );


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

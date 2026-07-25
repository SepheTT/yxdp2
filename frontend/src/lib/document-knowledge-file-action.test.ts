/**
 * 资料库文件详情里「文档知识」区的状态→动作映射.
 * Run with: npx tsx src/lib/document-knowledge-file-action.test.ts
 *
 * Every resolver state must map to exactly one action, and none of them may
 * offer "建立文档知识" for a document that already exists — that is how a user
 * ends up with two documents for one file.
 */
import assert from "node:assert/strict";

import {
  getDocumentKnowledgeFileAction,
  resolveDocumentKnowledgeNavigation,
} from "./document-distillation-workbench";

function run() {
  const create = getDocumentKnowledgeFileAction({ status: "unlinked" });
  assert.equal(create.label, "建立文档知识");
  assert.equal(create.kind, "create");
  assert.equal(create.disabled, false);

  assert.equal(getDocumentKnowledgeFileAction({ status: "ready" }).label, "打开文档知识");
  assert.equal(getDocumentKnowledgeFileAction({ status: "ready" }).kind, "open");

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
    getDocumentKnowledgeFileAction({ status: "ready", sourceFileAvailable: false }).disabled,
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
      getDocumentKnowledgeFileAction({ status: "ready" }),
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
      getDocumentKnowledgeFileAction({ status: "ready" }),
      null,
    ),
    { kind: "intake" },
  );

  console.log("document knowledge file action mapping: passed");
}

run();

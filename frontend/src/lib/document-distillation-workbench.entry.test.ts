/**
 * Single-document detail entry/return contract.
 * Run with: npx tsx src/lib/document-distillation-workbench.entry.test.ts
 *
 * The detail page is reachable from two places and must go back to the one the
 * user actually came from. The source is carried as a closed enum plus an opaque
 * file id — never an arbitrary return URL, which would be an open redirect and
 * would also let a stale link resurrect arbitrary page state.
 */
import assert from "node:assert/strict";

import {
  buildDocumentWorkbenchBackTarget,
  buildDocumentWorkbenchDocumentUrl,
  parseDocumentWorkbenchEntry,
} from "./document-distillation-workbench";

function params(query: string): URLSearchParams {
  return new URLSearchParams(query);
}

function run() {
  // ─── parsing ───────────────────────────────────────────────────────
  assert.deepEqual(
    parseDocumentWorkbenchEntry(params("entry=library&library_file_id=file-1")),
    { entry: "library", libraryFileId: "file-1" },
  );
  assert.deepEqual(parseDocumentWorkbenchEntry(params("entry=workspace")), {
    entry: "workspace",
    libraryFileId: null,
  });

  // Missing, unknown, or hostile values all collapse to the workspace default.
  for (const query of ["", "entry=", "entry=nonsense", "entry=LIBRARY%00"]) {
    assert.deepEqual(
      parseDocumentWorkbenchEntry(params(query)),
      { entry: "workspace", libraryFileId: null },
      `query ${query} should fall back to workspace`,
    );
  }

  // entry=library without a file id cannot build a library return target, so it
  // must not pretend it came from the library.
  assert.deepEqual(parseDocumentWorkbenchEntry(params("entry=library")), {
    entry: "workspace",
    libraryFileId: null,
  });

  // library_file_id is only meaningful for entry=library.
  assert.deepEqual(
    parseDocumentWorkbenchEntry(params("entry=workspace&library_file_id=file-1")),
    { entry: "workspace", libraryFileId: null },
  );

  // ─── back targets ──────────────────────────────────────────────────
  assert.equal(
    buildDocumentWorkbenchBackTarget({ entry: "library", libraryFileId: "file-1" }),
    "/library?category=my_files&file_id=file-1",
  );
  assert.equal(
    buildDocumentWorkbenchBackTarget({ entry: "workspace", libraryFileId: null }),
    "/document-distillation",
  );
  // Ids are encoded, not interpolated raw.
  assert.equal(
    buildDocumentWorkbenchBackTarget({ entry: "library", libraryFileId: "a b&c=d" }),
    "/library?category=my_files&file_id=a+b%26c%3Dd",
  );

  // ─── detail urls keep the source across every internal navigation ──
  assert.equal(
    buildDocumentWorkbenchDocumentUrl("doc-1", { entry: "workspace", libraryFileId: null }),
    "/document-distillation/documents/doc-1?entry=workspace",
  );
  assert.equal(
    buildDocumentWorkbenchDocumentUrl("doc-1", {
      entry: "library",
      libraryFileId: "file-1",
    }),
    "/document-distillation/documents/doc-1?entry=library&library_file_id=file-1",
  );
  // Tab/run switches must not drop the source.
  assert.equal(
    buildDocumentWorkbenchDocumentUrl(
      "doc-1",
      { entry: "library", libraryFileId: "file-1" },
      { tab: "review", run: "run-1" },
    ),
    "/document-distillation/documents/doc-1?entry=library&library_file_id=file-1&tab=review&run=run-1",
  );
  // Undefined extras are omitted rather than serialised as "undefined".
  assert.equal(
    buildDocumentWorkbenchDocumentUrl(
      "doc-1",
      { entry: "workspace", libraryFileId: null },
      { tab: "source", run: undefined },
    ),
    "/document-distillation/documents/doc-1?entry=workspace&tab=source",
  );
  // Document ids are encoded too.
  assert.ok(
    buildDocumentWorkbenchDocumentUrl("doc/../evil", {
      entry: "workspace",
      libraryFileId: null,
    }).startsWith("/document-distillation/documents/doc%2F..%2Fevil?"),
  );

  console.log("document-distillation workbench entry contract: passed");
}

run();

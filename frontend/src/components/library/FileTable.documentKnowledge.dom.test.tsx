/**
 * 资料库's 文档知识 filter is a *server* filter.
 *
 * Filtering the already-loaded page in the client would silently disagree with
 * `total` and with the next page, so what this pins is the request: choosing
 * 具备文档知识 must reach the API as `document_knowledge=available`, alongside the
 * filters that were already there.
 */
import assert from "node:assert/strict";

process.env.NEXT_PUBLIC_API_BASE_URL = "http://localhost/api/v1";

const requestedUrls: string[] = [];

async function run() {
  (globalThis as Record<string, unknown>).fetch = async (input: unknown) => {
    requestedUrls.push(String(input));
    return {
      ok: true,
      status: 200,
      json: async () => ({ ok: true, data: { items: [], total: 0, page: 1, page_size: 20 } }),
    } as unknown as Response;
  };

  const { listLibraryFiles } = await import("../../lib/api");

  await listLibraryFiles({ document_knowledge: "available", q: "指南", page: 2 });
  const withFilter = requestedUrls.at(-1) || "";
  assert.match(withFilter, /document_knowledge=available/, "the filter must be sent to the server");
  assert.match(withFilter, /q=/, "it composes with the existing keyword filter");
  assert.match(withFilter, /page=2/, "it composes with pagination");

  await listLibraryFiles({ document_knowledge: "none" });
  assert.match(requestedUrls.at(-1) || "", /document_knowledge=none/);

  // 全部 must not pin the parameter, so the default listing is unchanged.
  await listLibraryFiles({});
  assert.doesNotMatch(requestedUrls.at(-1) || "", /document_knowledge=/);

  console.log("FileTable documentKnowledge API contract test: passed");
}

void run().catch((error) => {
  console.error(error);
  process.exit(1);
});

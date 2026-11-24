import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";
import { internalRunHref } from "../../src/lib/external-facade";
import { canAccessProductCapability, matchProductCapability } from "../../src/lib/product-capabilities";
// Source assertions pin copy and breadcrumbs, with no application/credential import.
// Only selected benign UI lines enter assertion diagnostics.
function lines(file: string, pattern: RegExp): string[] {
  return readFileSync(new URL(`../../src/${file}`, import.meta.url), "utf8").split("\n")
    .filter(line => !/\b[A-Z_]*(?:KEY|TOKEN|SECRET|PASSWORD|DSN)\b|:\/\/[^ /]+:[^ /]+@/.test(line))
    .filter(line => pattern.test(line));
}
for (const [name, label, href] of [
  ["external-apis", "管理中心", "/platform-config"],
  ["external-tenants", "管理中心", "/platform-config"],
  ["kb", "资料库", "/library"],
] as const) {
  test(`B14 ${name} breadcrumbs return to ${label}`, () => {
    const matches = lines(`app/(admin)/${name}/page.tsx`, new RegExp(`label: "${label}"`));
    assert.ok(matches.length > 0);
    for (const line of matches) assert.ok(line.includes(`label: "${label}", href: "${href}"`));
    const entry = matchProductCapability(`/${name}`)!;
    assert.ok(entry);
    assert.equal(canAccessProductCapability(entry, { role: "viewer" }), false);
    assert.equal(canAccessProductCapability(entry, { role: "member" }), false);
    assert.equal(canAccessProductCapability(entry, { role: "admin" }), true);
  });
}
test("B16 both confirmation dialogs match fixed library PDF behavior", () => {
  const confirmations = lines("app/(admin)/admin-settings/page.tsx", /此设置影响/);
  assert.equal(confirmations.length, 2);
  for (const line of confirmations) {
    assert.match(line, /新建病例分析任务与沙箱运行/);
    assert.match(line, /资料库 PDF 固定使用 MinerU/);
    assert.doesNotMatch(line, /影响新上传知识库/);
  }
  const upload = lines("app/(admin)/kb/page.tsx", /await uploadKbLibraryDocuments/);
  assert.equal(upload.length, 1);
  const apiSource = readFileSync(new URL("../../src/lib/api.ts", import.meta.url), "utf8");
  const adapter = apiSource.match(/export async function uploadKbLibraryDocuments[\s\S]*?\n\}\n/)?.[0];
  assert.ok(adapter && /await uploadLibraryFiles\(\{\s*files: payload\.files,\s*upload_origin: "kb"/.test(adapter));
});
test("B18 review and general internal runs go directly to unified result detail", () => {
  for (const kind of ["review_run", "general_run"]) assert.equal(internalRunHref({ kind, run_id: "same/id" }), "/skill-runs/same%2Fid");
  assert.equal(internalRunHref({ kind: "review_run" }), null);
  assert.equal(internalRunHref({ kind: "unknown", run_id: "run" }), null);
  assert.equal(internalRunHref(null), null);
  assert.equal(lines("app/(admin)/external-apis/page.tsx", /internalRunHref/).length >= 2, true, "page uses the tested resolver");
});

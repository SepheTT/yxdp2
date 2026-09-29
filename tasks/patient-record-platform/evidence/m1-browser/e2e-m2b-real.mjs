// M2-B 真实端到端：界面上传样例 → 轮询进度接口（真实云端 OCR）→ 统计页面状态。
import fs from "node:fs";
import { open, BASE, SAMPLES } from "./lib.mjs";
const key = process.argv[2] || "s3";
const API = "http://127.0.0.1:8100/api/v1/patient-records";
const out = `${new URL(".", import.meta.url).pathname}e2e-m2b-${key}.log`;
const log = (s) => { const line = `${new Date().toISOString().slice(11, 19)} ${s}`; console.log(line); fs.appendFileSync(out, line + "\n"); };

const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}/patient-records`); await page.waitForTimeout(2000);
await page.getByRole("button", { name: /上传病历/ }).first().click(); await page.waitForTimeout(1500);
const t0 = Date.now();
await page.locator('input[type="file"]').first().setInputFiles(SAMPLES[key]);
await page.waitForURL(/\/patient-records\/uploads\/(?!new)/, { timeout: 300000 });
const vid = page.url().split("/uploads/")[1].split("?")[0];
log(`uploaded ${key} version=${vid}`);
const get = (path) => page.evaluate(async ([url]) => {
  const r = await fetch(url, { headers: { Authorization: `Bearer ${localStorage.getItem("auth_token")}` } });
  return { status: r.status, body: await r.json().catch(() => null) };
}, [`${API}${path}`]);
let last = "";
for (let i = 0; i < 80; i++) {            // 最长约 40 分钟
  const r = await get(`/versions/${vid}/progress`);
  const d = r.body?.data ?? r.body;
  const line = d ? `stage=${d.stage} processed=${d.processed_pages}/${d.total_pages} ok=${d.success_pages} failed=${d.failed_pages} pending=${d.pending_pages} low=${d.low_confidence_pages} review=${d.needs_review_pages} blank=${d.suspected_blank_pages}` : `http ${r.status}`;
  if (line !== last) { log(`${((Date.now() - t0) / 1000).toFixed(0)}s ${line}`); last = line; }
  if (d && d.recognition_status === "complete") break;
  await page.waitForTimeout(30000);
}
const pages = await get(`/versions/${vid}/pages`);
const rows = pages.body?.data?.items ?? pages.body?.data ?? [];
const failed = (Array.isArray(rows) ? rows : []).filter((p) => p.status === "failed").map((p) => `${p.page_no}:${p.failure_reason}`);
log(`failed pages: ${failed.join(" | ") || "none"}`);
const c = await get(`/versions/${vid}/pages/117/content`);
const units = c.body?.data?.units ?? c.body?.data?.items ?? [];
log(`p117 content units=${units.length} chars=${units.reduce((a, u) => a + (u.full_text || "").length, 0)}`);
await browser.close();

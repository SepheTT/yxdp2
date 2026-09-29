// M2 浏览器验收：样例 3（已处理完）确认身份 → 详情页进度横幅、页面列表、三种显示方式、
// 扫描页转录与框选、手写页质量提示、1366 宽度。
import fs from "node:fs";
import { open, shot, BASE } from "./lib.mjs";
const vid = process.argv[2];
const dir = new URL(".", import.meta.url).pathname;
const txt = async (page, name) => fs.writeFileSync(`${dir}${name}.txt`, await page.locator("main").innerText());

const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}/patient-records/uploads/${vid}`); await page.waitForTimeout(6000);
await shot(page, "60-upload-progress"); await txt(page, "60-upload-progress");
// 身份：医院如有冲突选第一个
const hosp = page.locator("fieldset", { hasText: "医院" }).first();
if (await hosp.count()) { const r = hosp.locator('input[type="radio"]').first(); if (await r.count()) await r.check().catch(() => {}); }
await page.getByRole("button", { name: /确认并进入病历/ }).click();
await page.waitForURL(/\/patient-records\/(?!uploads)[^/?]+/, { timeout: 30000 });
await page.waitForTimeout(5000);
const eid = page.url().split("/patient-records/")[1].split("?")[0];
console.log("encounter", eid);
await shot(page, "61-detail-default"); await txt(page, "61-detail-default");

// 跳到第 40 页（长期医嘱单，扫描表格）
const go = async (n) => { const inp = page.locator('input[type="number"], input[inputmode="numeric"]').first(); await inp.fill(String(n)); await page.getByRole("button", { name: "跳转" }).first().click(); await page.waitForTimeout(3500); };
for (const mode of ["对照", "转录", "原件"]) {
  const b = page.getByRole("button", { name: mode, exact: true }).or(page.getByRole("tab", { name: mode, exact: true }));
  if (await b.count()) { await b.first().click(); await page.waitForTimeout(1500); }
  if (mode === "对照") { await go(40); }
  await shot(page, `62-p40-${mode}`);
}
// 对照模式下点击转录中的一个块，看原页高亮
await page.getByRole("button", { name: "对照", exact: true }).or(page.getByRole("tab", { name: "对照", exact: true })).first().click();
await page.waitForTimeout(1500);
const block = page.locator('[data-unit-id], [data-testid*="transcript"] button, [role="button"]').filter({ hasText: /医嘱|日期|时间/ }).first();
if (await block.count()) { await block.click(); await page.waitForTimeout(1200); }
await shot(page, "63-p40-highlight"); await txt(page, "63-p40-highlight");
// 手写页 58
await go(58); await shot(page, "64-p58"); await txt(page, "64-p58");
// 页面列表筛选
const filter = page.getByRole("button", { name: /只看低可信度|低可信度/ }).first();
if (await filter.count()) { await filter.click(); await page.waitForTimeout(1500); await shot(page, "65-filter-low"); }
// 1366 宽度
await page.setViewportSize({ width: 1366, height: 800 }); await page.waitForTimeout(1500);
await shot(page, "66-1366");
await browser.close();

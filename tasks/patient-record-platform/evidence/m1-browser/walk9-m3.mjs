// M3 浏览器验收：文书目录跳转、搜索（子串/零结果/连续点选/耗时）、表格查看、1366。
import fs from "node:fs";
import { open, shot, BASE } from "./lib.mjs";
const [s3eid, s1eid] = process.argv.slice(2);
const dir = new URL(".", import.meta.url).pathname;
const txt = async (page, name) => fs.writeFileSync(`${dir}${name}.txt`, await page.locator("main").innerText());
const search = async (page, q) => {
  const box = page.locator("#record-search");
  await box.fill(q);
  const t0 = Date.now();
  const resp = page.waitForResponse((r) => r.url().includes("/search?"), { timeout: 60000 });
  await box.press("Enter");
  const r = await resp; console.log(`search "${q}" http=${r.status()} ${Date.now() - t0}ms`);
  await page.waitForTimeout(1500);
};

const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}/patient-records/${s3eid}`); await page.waitForTimeout(6000);
const tocBtn = page.getByRole("button", { name: /展开目录|文书目录/ }).first();
if (await tocBtn.count()) { await tocBtn.click(); await page.waitForTimeout(1500); }
await shot(page, "90-s3-toc"); await txt(page, "90-s3-toc");
// 点击目录中的"医嘱单（临时）"
const tocItem = page.locator("button:visible, a:visible, li:visible").filter({ hasText: /医嘱单（临时）/ }).last();
console.log("toc item count:", await tocItem.count());
await tocItem.scrollIntoViewIfNeeded(); await tocItem.click({ timeout: 5000 }); await page.waitForTimeout(3000);
await shot(page, "91-s3-toc-jump");
console.log("toc still open after jump:", await page.getByRole("button", { name: "收起目录" }).count());
// 搜索：子串
await search(page, "他唑巴坦");
await shot(page, "92-s3-search"); await txt(page, "92-s3-search");
const hits = page.locator('aside[aria-label="搜索结果"] button').filter({ hasText: /第 \d+ 页/ });
const n = await hits.count(); console.log("result items with 他唑巴坦:", n);
if (n > 1) { await hits.nth(0).click(); await page.waitForTimeout(2500); await shot(page, "93-s3-hit1"); await hits.nth(1).click(); await page.waitForTimeout(2500); await shot(page, "94-s3-hit2"); }
// 零结果
await search(page, "阿莫西林克拉维酸XYZ");
await shot(page, "95-s3-zero"); await txt(page, "95-s3-zero");
await browser.close();

// 电子版：表格查看
const b = await open("prp_member_a");
await b.page.goto(`${BASE}/patient-records/${s1eid}?page=28`); await b.page.waitForTimeout(6000);
await b.page.getByRole("button", { name: "转录", exact: true }).first().click(); await b.page.waitForTimeout(2000);
const tv = b.page.getByRole("button", { name: /查看表格/ }).first();
if (await tv.count()) { await tv.click(); await b.page.waitForTimeout(3000); }
await shot(b.page, "96-s1-table-view");
await search(b.page, "甲泼尼龙");
await shot(b.page, "97-s1-search");
await b.browser.close();

const c = await open("prp_member_a", { width: 1366, height: 768 });
await c.page.goto(`${BASE}/patient-records/${s3eid}?page=40`); await c.page.waitForTimeout(6000);
await search(c.page, "氯化钠");
await shot(c.page, "98-1366-search");
await c.browser.close();

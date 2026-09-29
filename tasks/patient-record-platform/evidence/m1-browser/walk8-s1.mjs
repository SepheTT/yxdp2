// 电子版样例 1：对照模式第 28 页（医嘱单表格），点击转录块框选。
import fs from "node:fs";
import { open, shot, BASE } from "./lib.mjs";
const eid = process.argv[2];
const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}/patient-records/${eid}?page=28`); await page.waitForTimeout(6000);
await page.getByRole("button", { name: "对照", exact: true }).first().click(); await page.waitForTimeout(2500);
const t = page.getByText("长 期 医 嘱 单").or(page.getByText("长期医嘱单")).last();
await t.click({ timeout: 3000 }).catch(() => console.log("click skipped"));
await shot(page, "80-s1-p28-compare");
fs.writeFileSync(new URL("80-s1-p28-compare.txt", import.meta.url), await page.locator("main").innerText());
await browser.close();

// M5 验收（一）：样例 1 再上传为已有就诊的新版本；看版本面板（新版处理中、默认仍是旧版）。
import fs from "node:fs";
import { open, shot, BASE, SAMPLES } from "./lib.mjs";
const dir = new URL(".", import.meta.url).pathname;
const txt = async (page, name) => fs.writeFileSync(`${dir}${name}.txt`, await page.locator("main").innerText());
const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}/patient-records`); await page.waitForTimeout(2000);
await page.getByRole("button", { name: /上传病历/ }).first().click(); await page.waitForTimeout(1500);
await page.locator('input[type="file"]').first().setInputFiles(SAMPLES.s1);
await page.waitForURL(/\/patient-records\/uploads\/(?!new)/, { timeout: 120000 });
for (let i = 0; i < 24; i++) { if (/1217263/.test(await page.locator("main").innerText())) break; await page.waitForTimeout(5000); }
await shot(page, "60-reupload-identity"); await txt(page, "60-reupload-identity");
console.log("upload url:", page.url());
await browser.close();

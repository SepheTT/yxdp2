// M5 回放：上传指定样例，等身份候选出现，输出候选文字。用法：node walk13-upload.mjs <user> <s1|s2|s3> <shot>
import fs from "node:fs";
import { open, shot, BASE, SAMPLES } from "./lib.mjs";
const [user, sample, name] = process.argv.slice(2);
const dir = new URL(".", import.meta.url).pathname;
const { browser, page } = await open(user);
await page.goto(`${BASE}/patient-records`); await page.waitForTimeout(2000);
await page.getByRole("button", { name: /上传病历/ }).first().click(); await page.waitForTimeout(1500);
await page.locator('input[type="file"]').first().setInputFiles(SAMPLES[sample]);
await page.waitForURL(/\/patient-records\/uploads\/(?!new)/, { timeout: 180000 });
for (let i = 0; i < 60; i++) { if (!/正在查找病案号|正在读取|正在上传/.test(await page.locator("main").innerText())) break; await page.waitForTimeout(5000); }
await page.waitForTimeout(3000);
await shot(page, name); fs.writeFileSync(`${dir}${name}.txt`, await page.locator("main").innerText());
console.log("upload url:", page.url());
console.log((await page.locator("main").innerText()).slice(0, 1500));
await browser.close();

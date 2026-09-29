// M1 验收第四段：扫描件（样例 2）走手工补号流程；大文件（样例 3，92.5MB）上传。
import fs from "node:fs";
import { open, shot, BASE, SAMPLES } from "./lib.mjs";
const dir = new URL(".", import.meta.url).pathname;
const { browser, page } = await open("prp_member_a");
for (const [key, tag] of [["s2", "40-s2"], ["s3", "41-s3"]]) {
  await page.goto(`${BASE}/patient-records`); await page.waitForTimeout(2000);
  await page.getByRole("button", { name: /上传病历/ }).first().click();
  await page.waitForTimeout(1500);
  const t0 = Date.now();
  await page.locator('input[type="file"]').first().setInputFiles(SAMPLES[key]);
  await page.waitForURL(/\/patient-records\/uploads\/(?!new)/, { timeout: 300000 });
  console.log(tag, "upload+redirect seconds:", ((Date.now() - t0) / 1000).toFixed(1));
  await page.waitForTimeout(45000); // 等后台身份识别（每 15 秒派发）
  await page.reload(); await page.waitForTimeout(5000);
  await shot(page, `${tag}-identity`);
  fs.writeFileSync(`${dir}${tag}-identity.txt`, await page.locator("main").innerText());
}
await browser.close();

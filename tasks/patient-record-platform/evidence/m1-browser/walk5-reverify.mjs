// M1 修复后复验：新上传样例 1 → 不刷新页面等识别结果(F1) → 候选正确(B1/B2) → 直接确认
// → 详情标题(F2)、单版本不显示版本提示(F5) → 作废文案(F4) → 成员 B 看到干净的"未找到"(F3)。
import fs from "node:fs";
import { open, shot, BASE, SAMPLES } from "./lib.mjs";
const dir = new URL(".", import.meta.url).pathname;
const txt = async (page, name) => fs.writeFileSync(`${dir}${name}.txt`, await page.locator("main").innerText());

const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}/patient-records`); await page.waitForTimeout(2000);
await page.getByRole("button", { name: /上传病历/ }).first().click(); await page.waitForTimeout(1500);
await page.locator('input[type="file"]').first().setInputFiles(SAMPLES.s1);
await page.waitForURL(/\/patient-records\/uploads\/(?!new)/, { timeout: 120000 });
let found = false;
for (let i = 0; i < 18; i++) {           // 最多 90 秒，期间不刷新页面
  const t = await page.locator("main").innerText();
  if (/1217263/.test(t)) { found = true; break; }
  await page.waitForTimeout(5000);
}
console.log("F1 candidates appeared without reload:", found);
await shot(page, "50-identity-auto"); await txt(page, "50-identity-auto");

await page.getByRole("button", { name: /确认并进入病历/ }).click();
await page.waitForURL(/\/patient-records\/(?!uploads)[^/?]+/, { timeout: 30000 });
await page.waitForTimeout(4000);
await shot(page, "51-detail"); await txt(page, "51-detail");
const eid = page.url().split("/patient-records/")[1].split("?")[0];
console.log("encounter:", eid);

await page.getByRole("button", { name: "操作", exact: true }).first().click(); await page.waitForTimeout(600);
await shot(page, "52-menu");
const items = await page.getByRole("menuitem").allInnerTexts();
console.log("menu items:", items.join(" | "));
await page.getByRole("menuitem", { name: /作废/ }).first().click(); await page.waitForTimeout(800);
await shot(page, "53-void-dialog");
console.log("dialog:", (await page.getByRole("dialog").innerText()).replace(/\s+/g, " "));
await page.getByRole("button", { name: "取消" }).click();
await browser.close();

const b = await open("prp_member_b");
await b.page.goto(`${BASE}/patient-records/${eid}`); await b.page.waitForTimeout(3000);
await shot(b.page, "54-member-b-notfound");
console.log("member B sees:", (await b.page.locator("main").innerText()).replace(/\s+/g, " ").slice(0, 200));
await b.browser.close();

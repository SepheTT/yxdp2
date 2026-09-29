// M5 验收（八）：fix2 后复看合并对话框（只看不提交）。
import { open, shot, BASE } from "./lib.mjs";
const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}/patient-records`); await page.waitForTimeout(5000);
const row = page.locator("tr", { hasText: "济南市儿童医院 · 住院次数 2" }).first();
await row.getByRole("link", { name: "查看" }).or(row.getByRole("button", { name: "查看" })).first().click();
await page.waitForTimeout(6000);
await page.getByRole("button", { name: "操作", exact: true }).first().click(); await page.waitForTimeout(600);
await page.getByRole("menuitem", { name: /合并/ }).first().click(); await page.waitForTimeout(3000);
const dlg = page.getByRole("dialog").last();
console.log("candidates:", (await dlg.getByRole("button").allInnerTexts()).filter((t) => /病案号|已有记录/.test(t)).join(" || "));
await dlg.getByRole("button", { name: /病案号/ }).first().click(); await page.waitForTimeout(1500);
await shot(page, "81-merge-compare-fix3");
console.log("compare:", (await dlg.innerText()).replace(/\s+/g, " ").slice(0, 900));
await browser.close();

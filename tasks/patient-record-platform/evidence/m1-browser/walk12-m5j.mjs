// M5 验收（七）：从"已作废"列表恢复整条病历。
import { open, shot, BASE } from "./lib.mjs";
const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}/patient-records?status=voided`); await page.waitForTimeout(5000);
const row = page.locator("tr", { hasText: "济南市儿童医院 · 住院次数 2" }).first();
await row.getByRole("button", { name: "更多" }).click(); await page.waitForTimeout(600);
console.log("menu:", (await page.getByRole("menuitem").allInnerTexts()).join(" | "));
await page.getByRole("menuitem", { name: /恢复/ }).first().click(); await page.waitForTimeout(1500);
const dlg = page.getByRole("dialog").last();
await shot(page, "78-restore-record-dialog");
console.log("restore dialog:", (await dlg.innerText()).replace(/\s+/g, " "));
await dlg.getByRole("button", { name: /恢复/ }).last().click(); await page.waitForTimeout(4000);
await page.goto(`${BASE}/patient-records`); await page.waitForTimeout(4000);
await shot(page, "79-list-after-restore");
const t = await page.locator("main").innerText();
console.log("restored in default list:", t.includes("济南市儿童医院 · 住院次数 2"));
await browser.close();

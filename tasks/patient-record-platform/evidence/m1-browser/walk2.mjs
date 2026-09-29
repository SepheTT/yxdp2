// M1 验收第二段：手工更正号码并确认 → 详情页翻页 → 作废 / 恢复。
import fs from "node:fs";
import { open, shot, BASE } from "./lib.mjs";
const id = process.argv[2];
const { browser, page } = await open("prp_member_a");
const dump = async (name) => fs.writeFileSync(`${new URL(".", import.meta.url).pathname}${name}.txt`, await page.locator("main").innerText());

await page.goto(`${BASE}/patient-records/uploads/${id}`);
await page.waitForTimeout(4000);

// 1. 更正病案号
const mrn = page.locator("fieldset", { hasText: "病案号" }).first();
await mrn.getByRole("button", { name: "修改候选值" }).click();
await mrn.locator("input:not([type=radio])").fill("1217263");
// 2. 更正医院
const hosp = page.locator("fieldset", { hasText: "医院" }).first();
await hosp.getByRole("button", { name: "修改候选值" }).click();
await hosp.locator("input:not([type=radio])").fill("济南市儿童医院");
await page.waitForTimeout(500);
await shot(page, "10-corrected");
await dump("10-corrected");

// 3. 修改依据：找预设选项
const preset = page.getByText("识别有误，已按原件更正").first();
if (await preset.count()) { await preset.click().catch(() => {}); }
const basisSelect = page.locator("select").filter({ hasText: "识别有误" });
if (await basisSelect.count()) await basisSelect.first().selectOption({ label: "识别有误，已按原件更正" });
await page.waitForTimeout(500);
await page.mouse.wheel(0, 1200);
await page.waitForTimeout(500);
await shot(page, "11-basis");

// 4. 确认
await page.getByRole("button", { name: /确认并进入病历/ }).click();
await page.waitForURL(/\/patient-records\/(?!uploads)/, { timeout: 20000 }).catch(() => {});
await page.waitForTimeout(3000);
await shot(page, "12-detail");
await dump("12-detail");

// 5. 翻页、跳页、键盘
await page.getByRole("button", { name: "下一页" }).click();
await page.waitForTimeout(1500);
const pageInput = page.locator('input[type="number"], input[inputmode="numeric"]').first();
await pageInput.fill("28");
await page.getByRole("button", { name: "跳转" }).click();
await page.waitForTimeout(2500);
await shot(page, "13-detail-p28");
await page.keyboard.press("ArrowRight");
await page.waitForTimeout(2000);
await shot(page, "14-detail-arrow");
console.log("detail url:", page.url());
await browser.close();

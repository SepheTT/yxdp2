// M5 验收（三）：版本面板、历史版本横幅、作废第2版后回到第1版、恢复。
import fs from "node:fs";
import { open, shot, BASE } from "./lib.mjs";
const [eid] = process.argv.slice(2);
const dir = new URL(".", import.meta.url).pathname;
const txt = async (page, name) => fs.writeFileSync(`${dir}${name}.txt`, await page.locator("main").innerText());
const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}/patient-records/${eid}`); await page.waitForTimeout(6000);
console.log("default url:", page.url());
await page.getByRole("button", { name: /上传版本/ }).first().click(); await page.waitForTimeout(1500);
await shot(page, "67-version-panel");
console.log("panel:", (await page.getByRole("dialog").innerText()).replace(/\s+/g, " ").slice(0, 400));
// 查看第1版
await page.getByRole("dialog").getByRole("button", { name: /查看/ }).last().click(); await page.waitForTimeout(5000);
await shot(page, "68-view-v1"); console.log("v1 url:", page.url());
console.log("banner:", (await page.locator("main").innerText()).split("\n").filter((l) => /当前查看|后续上传|最新有效/.test(l)).join(" | "));
// 作废第2版
await page.getByRole("button", { name: /上传版本/ }).first().click(); await page.waitForTimeout(1200);
const panel = page.getByRole("dialog");
await panel.getByRole("button", { name: /作废/ }).first().click(); await page.waitForTimeout(1200);
await shot(page, "69-void-v2-confirm");
console.log("void dialog:", (await page.getByRole("dialog").last().innerText()).replace(/\s+/g, " ").slice(0, 300));
await page.getByRole("dialog").last().getByRole("button", { name: /确认作废|作废/ }).last().click(); await page.waitForTimeout(4000);
await page.goto(`${BASE}/patient-records/${eid}`); await page.waitForTimeout(5000);
console.log("default after void:", page.url());
await page.getByRole("button", { name: /上传版本/ }).first().click(); await page.waitForTimeout(1200);
await shot(page, "70-panel-after-void");
console.log("panel after void:", (await page.getByRole("dialog").innerText()).replace(/\s+/g, " ").slice(0, 300));
// 恢复第2版
await page.getByRole("dialog").getByRole("button", { name: /恢复/ }).first().click(); await page.waitForTimeout(1200);
await shot(page, "71-restore-confirm");
console.log("restore dialog:", (await page.getByRole("dialog").last().innerText()).replace(/\s+/g, " ").slice(0, 300));
await page.getByRole("dialog").last().getByRole("button", { name: /确认恢复|恢复/ }).last().click(); await page.waitForTimeout(4000);
await page.goto(`${BASE}/patient-records/${eid}`); await page.waitForTimeout(5000);
console.log("default after restore:", page.url());
await browser.close();

// 选中识别出的候选号码，追加为已有就诊的新版本。用法：node walk13-append.mjs <user> <uploadId> <shot> <值正则>...
import fs from "node:fs";
import { open, shot, BASE } from "./lib.mjs";
const [user, uploadId, name, ...values] = process.argv.slice(2);
const dir = new URL(".", import.meta.url).pathname;
const { browser, page } = await open(user);
page.on("response", async (r) => { if (/identity-confirmation/.test(r.url())) console.log("resp", r.status(), (await r.text()).slice(0, 200)); });
await page.goto(`${BASE}/patient-records/uploads/${uploadId}`); await page.waitForTimeout(6000);
for (const v of values) await page.getByRole("radio", { name: new RegExp(v) }).first().check().catch((e) => console.log("radio", v, e.message.slice(0, 60)));
await page.getByText("保存为已有就诊的新版本").click(); await page.waitForTimeout(3000);
const t0 = await page.locator("main").innerText(); const i = t0.indexOf("保存方式"); console.log(t0.slice(i, i + 400));
await page.locator("label").filter({ hasText: /已有 \d+ 版/ }).first().click().catch((e) => console.log("pick:", e.message.slice(0, 80)));
await page.waitForTimeout(800);
await shot(page, name); fs.writeFileSync(`${dir}${name}.txt`, await page.locator("main").innerText());
await page.getByRole("button", { name: /确认并进入病历/ }).click(); await page.waitForTimeout(2000);
const dlg = page.getByRole("dialog");
if (await dlg.count()) {
  await shot(page, `${name}-dialog`);
  console.log("dialog:", (await dlg.last().innerText()).replace(/\s+/g, " "));
  await dlg.last().getByRole("button", { name: /追加新版本/ }).click();
}
await page.waitForTimeout(6000);
console.log("url:", page.url());
await browser.close();

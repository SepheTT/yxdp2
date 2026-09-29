// 手工添加号码并确认身份。用法：node walk13-manual-confirm.mjs <user> <uploadId> <mode:new|append> <shot> type=value ...
import fs from "node:fs";
import { open, shot, BASE } from "./lib.mjs";
const [user, uploadId, mode, name, ...pairs] = process.argv.slice(2);
const dir = new URL(".", import.meta.url).pathname;
const { browser, page } = await open(user);
page.on("response", async (r) => { if (/identity-confirmation/.test(r.url())) console.log("resp", r.status(), (await r.text()).slice(0, 200)); });
await page.goto(`${BASE}/patient-records/uploads/${uploadId}`); await page.waitForTimeout(6000);
for (const pair of pairs) {
  const [type, value] = pair.split("=");
  await page.getByLabel("号码类型").selectOption({ label: type });
  await page.getByLabel(/^号码$/).fill(value);
  await page.getByRole("button", { name: "添加号码" }).click(); await page.waitForTimeout(800);
}
const basis = page.getByText("补充未识别到的号码");
if (await basis.count()) await basis.first().click();
await page.getByText(mode === "new" ? "新建一次就诊" : "保存为已有就诊的新版本").click(); await page.waitForTimeout(2500);
if (mode === "append") await page.locator("label").filter({ hasText: /已有 \d+ 版/ }).first().click().catch((e) => console.log("pick:", e.message.slice(0, 80)));
await shot(page, name); fs.writeFileSync(`${dir}${name}.txt`, await page.locator("main").innerText());
await page.getByRole("button", { name: /确认并进入病历/ }).click(); await page.waitForTimeout(2000);
const d = page.getByRole("button", { name: "是同一次就诊，追加新版本" });
if (await d.count()) { console.log("hospital dialog shown"); await d.click(); }
await page.waitForTimeout(6000);
console.log("url:", page.url());
const t = await page.locator("main").innerText(); console.log(t.slice(0, 400));
await browser.close();

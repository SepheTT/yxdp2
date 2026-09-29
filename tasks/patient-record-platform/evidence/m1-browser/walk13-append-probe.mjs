import fs from "node:fs";
import { open, shot, BASE } from "./lib.mjs";
const [user, uploadId, name] = process.argv.slice(2);
const dir = new URL(".", import.meta.url).pathname;
const { browser, page } = await open(user);
await page.goto(`${BASE}/patient-records/uploads/${uploadId}`); await page.waitForTimeout(6000);
for (const r of await page.getByRole("radio").all()) { const n = await r.getAttribute("aria-label") ?? ""; }
const radios = page.locator('input[type="radio"]');
console.log("radios before:", await radios.count());
for (const lbl of ["124010052", "2024年01月02日", "590905"]) await page.getByRole("radio", { name: new RegExp(lbl) }).first().check().catch(() => {});
await page.getByText("保存为已有就诊的新版本").click(); await page.waitForTimeout(3000);
await shot(page, name);
const t = await page.locator("main").innerText(); fs.writeFileSync(`${dir}${name}.txt`, t);
const i = t.indexOf("保存方式"); console.log(t.slice(i, i + 800));
await browser.close();

import fs from "node:fs";
import { open, shot, BASE } from "./lib.mjs";
const [uploadId] = process.argv.slice(2);
const dir = new URL(".", import.meta.url).pathname;
const txt = async (page, name) => fs.writeFileSync(`${dir}${name}.txt`, await page.locator("main").innerText());
const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}/patient-records/uploads/${uploadId}`);
for (let i = 0; i < 24; i++) { if (!/正在查找病案号/.test(await page.locator("main").innerText())) break; await page.waitForTimeout(5000); }
await page.getByText("保存为已有就诊的新版本").click(); await page.waitForTimeout(2000);
await shot(page, "61-reupload-existing"); await txt(page, "61-reupload-existing");
await browser.close();

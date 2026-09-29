// M2 修复后复验：对照并排、扫描页框选、水印收起、号码/日期完整、1366、电子页表格说明。
import fs from "node:fs";
import { open, shot, BASE } from "./lib.mjs";
const [s3eid, s1eid] = process.argv.slice(2);
const dir = new URL(".", import.meta.url).pathname;
const txt = async (page, name) => fs.writeFileSync(`${dir}${name}.txt`, await page.locator("main").innerText());
const mode = async (page, m) => { await page.getByRole("button", { name: m, exact: true }).or(page.getByRole("tab", { name: m, exact: true })).first().click(); await page.waitForTimeout(2000); };

for (const [w, h, tag] of [[1440, 900, "1440"], [1366, 768, "1366"]]) {
  const { browser, page } = await open("prp_member_a", { width: w, height: h });
  await page.goto(`${BASE}/patient-records/${s3eid}?page=40`); await page.waitForTimeout(6000);
  await mode(page, "对照");
  await shot(page, `70-${tag}-p40-compare`); await txt(page, `70-${tag}-p40-compare`);
  // 点击转录中的"长期医嘱单"标题块
  const target = page.getByText("长期医嘱单", { exact: false }).last();
  if (await target.count()) { await target.click(); await page.waitForTimeout(1500); }
  await shot(page, `71-${tag}-p40-highlight`);
  if (tag === "1440") {
    await mode(page, "转录"); await shot(page, "72-p40-transcript"); await txt(page, "72-p40-transcript");
    await page.goto(`${BASE}/patient-records/${s1eid}?page=28`); await page.waitForTimeout(6000);
    await mode(page, "对照"); await shot(page, "73-s1-p28-compare"); await txt(page, "73-s1-p28-compare");
  }
  await browser.close();
}

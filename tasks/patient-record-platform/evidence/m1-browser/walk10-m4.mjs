// M4 浏览器验收：分类信息视图（七维度、出处跳转、状态、1366）。
import fs from "node:fs";
import { open, shot, BASE } from "./lib.mjs";
const [path, prefix = "10"] = process.argv.slice(2);
const dir = new URL(".", import.meta.url).pathname;
const txt = async (page, name) => fs.writeFileSync(`${dir}${name}.txt`, await page.locator("main").innerText());
for (const width of [1440, 1366]) {
  const { browser, page } = await open("prp_member_a", { width, height: 900 });
  await page.goto(`${BASE}${path}`); await page.waitForTimeout(6000);
  await page.getByRole("button", { name: "分类信息", exact: true }).first().click(); await page.waitForTimeout(3000);
  await shot(page, `${prefix}0-facts-${width}`); await txt(page, `${prefix}0-facts-${width}`);
  if (width === 1440) {
    for (const [i, name] of ["诊断", "医嘱", "检验", "检查", "生命体征", "手术", "基本信息", "费用"].entries()) {
      const tab = page.getByRole("tab", { name: new RegExp(name) }).or(page.getByRole("button", { name: new RegExp(`^${name}`) })).first();
      if (!(await tab.count())) { console.log("no tab", name); continue; }
      await tab.click(); await page.waitForTimeout(2000);
      await shot(page, `${prefix}${i + 1}-facts-${name}`); await txt(page, `${prefix}${i + 1}-facts-${name}`);
    }
    await page.getByRole("tab", { name: /诊断/ }).or(page.getByRole("button", { name: /^诊断/ })).first().click();
    await page.waitForTimeout(1500);
    const src = page.getByRole("button", { name: /第 ?\d+ ?页/ }).first();
    console.log("source links:", await page.getByRole("button", { name: /第 ?\d+ ?页/ }).count());
    if (await src.count()) { await src.click(); await page.waitForTimeout(4000); await shot(page, `${prefix}8-facts-jump`); console.log("after jump", page.url()); }
  }
  await browser.close();
}

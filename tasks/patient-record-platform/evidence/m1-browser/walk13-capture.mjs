// M5 回放：记录固定链接的内容（原件页转录 + 关键词搜索结果），用于上传/合并前后对比。
// 用法：node walk13-capture.mjs <label>   结果写到 m5-replay/<label>.json
import fs from "node:fs";
import { open, BASE } from "./lib.mjs";
const label = process.argv[2];
const dir = new URL("./m5-replay/", import.meta.url).pathname;
const LINKS = [
  ["s3-v1-p1", "/patient-records/aab07e27-14aa-4ac0-afd3-6cb459a216f1?version=668c8462-31ab-481b-8038-4d56790549b5&page=1"],
  ["s3-v1-p20", "/patient-records/aab07e27-14aa-4ac0-afd3-6cb459a216f1?version=668c8462-31ab-481b-8038-4d56790549b5&page=20"],
  ["s3-v1-p60", "/patient-records/aab07e27-14aa-4ac0-afd3-6cb459a216f1?version=668c8462-31ab-481b-8038-4d56790549b5&page=60"],
  ["s2-v1-p1", "/patient-records/385a258f-54e9-4e60-9d75-4014b242968a?version=fa25d58b-b212-4fa5-bd70-055359418865&page=1"],
  ["s2-v1-p10", "/patient-records/385a258f-54e9-4e60-9d75-4014b242968a?version=fa25d58b-b212-4fa5-bd70-055359418865&page=10"],
  ["s1-merged-old-p5", "/patient-records/8cc91020-e658-4ad9-a91b-28bbce332c5d?version=b3ffaced-fbfb-4226-b5c4-7abc5e9096d8&page=5"],
  ["s1-merged-new-p5", "/patient-records/89114c3d-dfdc-44f8-85e1-cf91d5a6c576?version=b3ffaced-fbfb-4226-b5c4-7abc5e9096d8&page=5"],
];
const clean = (t) => t.split("\n").map((l) => l.trim()).filter(Boolean)
  .filter((l) => !/分钟前|秒前|刚刚/.test(l)).join("\n");
const { browser, page } = await open("prp_member_a");
const out = {};
for (const [name, url] of LINKS) {
  await page.goto(`${BASE}${url}`); await page.waitForTimeout(6000);
  out[name] = { url, final: page.url().replace(BASE, ""), text: clean(await page.locator("main").innerText()) };
  if (name.endsWith("-p1")) {
    const box = page.getByPlaceholder("输入原文中的字").first();
    await box.fill("体温"); await page.getByRole("button", { name: "查找" }).first().click(); await page.waitForTimeout(5000);
    const body = await page.locator("body").innerText();
    out[`${name}-search`] = { text: clean(body.slice(body.indexOf("找到"))).slice(0, 6000) };
    await page.keyboard.press("Escape");
  }
  console.log(name, out[name].final, out[name].text.length);
}
fs.writeFileSync(`${dir}${label}.json`, JSON.stringify(out, null, 1));
await browser.close();

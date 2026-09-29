import fs from "node:fs";
import { open, BASE } from "./lib.mjs";
const [eid] = process.argv.slice(2);
const { browser, page } = await open("prp_member_a");
page.on("response", async (r) => { if (r.url().includes("crop.png")) { console.log("crop", r.status(), r.url().split("?")[1]); fs.writeFileSync("/private/tmp/claude-501/-Users-ryan-Documents-dev-vscodeprjs-yxdp2/4baa7d36-9702-42e2-9350-bdf4bbef5d46/scratchpad/crop.png", await r.body()); } });
await page.goto(`${BASE}/patient-records/${eid}?page=28`); await page.waitForTimeout(6000);
await page.getByRole("button", { name: "转录", exact: true }).first().click(); await page.waitForTimeout(2000);
await page.getByRole("button", { name: /查看表格/ }).first().click(); await page.waitForTimeout(4000);
console.log(await page.evaluate(() => {
  const d = document.querySelector('[role="dialog"][aria-label$="页表格"]');
  const top = document.elementFromPoint(100, 45);
  const chain = []; for (let e = d; e; e = e.parentElement) chain.push(e.tagName + (e.id ? "#" + e.id : ""));
  return { parentChain: chain.join(" < "), rect: d?.getBoundingClientRect().toJSON(),
    topAt100x45: top?.tagName + " " + (top?.className || "").toString().slice(0, 80), insideDialog: d?.contains(top) };
}));
const { shot } = await import("./lib.mjs"); await shot(page, "96-s1-table-view"); await browser.close();

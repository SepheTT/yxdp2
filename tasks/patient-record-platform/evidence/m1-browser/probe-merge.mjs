import { open, shot, BASE } from "./lib.mjs";
const [eid] = process.argv.slice(2);
const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}/patient-records/${eid}`); await page.waitForTimeout(5000);
await page.getByRole("button", { name: "操作", exact: true }).first().click(); await page.waitForTimeout(600);
await page.getByRole("menuitem", { name: /合并/ }).first().click(); await page.waitForTimeout(3000);
console.log(await page.getByRole("dialog").last().evaluate((d) => Array.from(d.querySelectorAll("button,input,[role]")).map((e) => `${e.tagName}:${e.getAttribute("role") || e.type || ""}:${(e.innerText || e.value || "").replace(/\s+/g, " ").slice(0, 50)}`).join("\n")));
await shot(page, "72-merge-dialog-initial");
await browser.close();

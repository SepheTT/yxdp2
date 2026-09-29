import { open, shot, BASE } from "./lib.mjs";
const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}/patient-records`); await page.waitForTimeout(5000);
await shot(page, "82-list-fix3");
console.log((await page.locator("tbody").innerText()).replace(/\n\s*\n/g, "\n"));
await browser.close();

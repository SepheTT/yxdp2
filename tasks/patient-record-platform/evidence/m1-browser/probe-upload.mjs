import { open, shot, BASE } from "./lib.mjs";
const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}${process.argv[2]}`); await page.waitForTimeout(8000);
await shot(page, "10-upload-page");
console.log((await page.locator("main").innerText()).slice(0, 800));
await browser.close();

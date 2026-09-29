import { open, BASE } from "./lib.mjs";
const [user, path] = process.argv.slice(2);
const { browser, page } = await open(user);
await page.goto(`${BASE}${path}`); await page.waitForTimeout(6000);
const t = await page.locator("main").innerText(); const i = t.indexOf("确认是哪次就诊");
console.log(t.slice(0, 900)); console.log("..."); console.log(t.slice(i, i + 900));
await browser.close();

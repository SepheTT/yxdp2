// M2 补充验收：可能有内容未识别的提示（s3 第 55 页）。
import { open, shot, BASE } from "./lib.mjs";
const [eid] = process.argv.slice(2);
const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}/patient-records/${eid}?page=55`); await page.waitForTimeout(7000);
await shot(page, "50-s3-p55-coverage-hint");
console.log((await page.locator("main").innerText()).split("\n").filter((l) => /未识别|原页|需核对/.test(l)).slice(0, 6));
await browser.close();

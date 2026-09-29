// M1 交付截图：列表、详情。
import { open, shot, BASE } from "./lib.mjs";
const eid = process.argv[2];
const { browser, page } = await open("prp_member_a");
await page.goto(`${BASE}/patient-records`); await page.waitForTimeout(3000); await shot(page, "M1-final-list");
await page.goto(`${BASE}/patient-records/${eid}?page=28`); await page.waitForTimeout(4000); await shot(page, "M1-final-detail");
await browser.close();

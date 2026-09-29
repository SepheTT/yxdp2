// M1 浏览器验收第一段：登录 → 空列表 → 上传样例 1 → 身份候选。
import { createRequire } from "node:module";
import fs from "node:fs";
const require = createRequire("/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/package.json");
const { chromium } = require("@playwright/test");

const BASE = "http://127.0.0.1:3100";
const OUT = new URL(".", import.meta.url).pathname;
const users = JSON.parse(fs.readFileSync("/Users/ryan/.yxdp2/prp-dev-test-users.json", "utf8"));
const SAMPLE1 = "/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/病历导出/山东省_济南市儿童医院_1217263_20260301.pdf";

const shot = async (page, name) => { await page.screenshot({ path: `${OUT}${name}.png`, fullPage: false }); console.log("shot", name, page.url()); };

const browser = await chromium.launch({ channel: "chrome", headless: true });
const ctx = await browser.newContext({ viewport: { width: 1440, height: 900 }, locale: "zh-CN" });
const page = await ctx.newPage();
page.on("console", (m) => { if (m.type() === "error") console.log("console.error:", m.text().slice(0, 200)); });

await page.goto(`${BASE}/login`);
await page.fill("#username", "prp_member_a");
await page.fill('input[type="password"]', users.prp_member_a.password);
await page.keyboard.press("Enter");
await page.waitForURL((u) => !u.pathname.startsWith("/login"), { timeout: 30000 });
await shot(page, "00-after-login");

await page.goto(`${BASE}/patient-records`);
await page.waitForLoadState("networkidle");
await shot(page, "01-list-empty");

// 进入上传：优先点页面上的"上传病历"按钮
const uploadBtn = page.getByRole("button", { name: /上传病历/ }).or(page.getByRole("link", { name: /上传病历/ }));
await uploadBtn.first().click();
await page.waitForLoadState("networkidle");
await shot(page, "02-upload-entry");

const input = page.locator('input[type="file"]').first();
await input.setInputFiles(SAMPLE1);
await page.waitForURL(/\/patient-records\/uploads\//, { timeout: 60000 }).catch(() => {});
await page.waitForTimeout(3000);
await shot(page, "03-uploaded");

// 等身份识别（worker 每 15 秒派发一次）
for (let i = 0; i < 12; i++) {
  const text = await page.locator("body").innerText();
  if (/病案号/.test(text) && /1217263/.test(text)) break;
  await page.waitForTimeout(5000);
}
await shot(page, "04-identity");
fs.writeFileSync(`${OUT}04-identity.txt`, await page.locator("main").innerText().catch(() => page.locator("body").innerText()));
console.log("upload url:", page.url());
await browser.close();

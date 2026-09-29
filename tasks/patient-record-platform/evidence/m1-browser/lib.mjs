// 验收脚本共用：用 Playwright 驱动系统 Chrome，登录隔离环境的测试账号。
import { createRequire } from "node:module";
import fs from "node:fs";
const require = createRequire("/Users/ryan/Documents/dev/vscodeprjs/yxdp2-wt-prp-impl/frontend/package.json");
const { chromium } = require("@playwright/test");

export const BASE = "http://127.0.0.1:3100";
export const OUT = new URL(".", import.meta.url).pathname;
export const users = JSON.parse(fs.readFileSync("/Users/ryan/.yxdp2/prp-dev-test-users.json", "utf8"));
export const SAMPLES = {
  s1: "/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/病历导出/山东省_济南市儿童医院_1217263_20260301.pdf",
  s2: "/Users/ryan/Downloads/病历/370283197605221824_49557184-0_590905_1_患者姓名.pdf",
  s3: "/Users/ryan/Downloads/病历/370283197605221824_49557184-y_124010052_1_患者姓名.pdf",
  s4: "/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/病历导出/山东省_济南市儿童医院_1238805_20260301.pdf",
  s5: "/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/病历导出/山东省_济南市儿童医院_1212419_20260213.pdf",
};

export async function open(username, { width = 1440, height = 900 } = {}) {
  const browser = await chromium.launch({ channel: "chrome", headless: true });
  const ctx = await browser.newContext({ viewport: { width, height }, locale: "zh-CN" });
  const page = await ctx.newPage();
  page.on("console", (m) => { if (m.type() === "error" && !/503|404/.test(m.text())) console.log("console.error:", m.text().slice(0, 200)); });
  await page.goto(`${BASE}/login`);
  await page.fill("#username", username);
  await page.fill('input[type="password"]', users[username].password);
  await page.keyboard.press("Enter");
  await page.waitForURL((u) => !u.pathname.startsWith("/login"), { timeout: 30000 });
  return { browser, page };
}

export async function shot(page, name) {
  await page.screenshot({ path: `${OUT}${name}.png` });
  console.log("shot", name, page.url().replace(BASE, ""));
}

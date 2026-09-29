// 阶段 2 M1 验收：选择病历 → 固定版本新建对话 → 四种直接操作 → 看原页 → 自由提问提示 → B 越权读取被拒。
import fs from "node:fs";
import { open, shot, BASE } from "./lib.mjs";
const dir = new URL(".", import.meta.url).pathname;
const say = (...a) => console.log(...a);
const { browser, page } = await open("prp_member_a");
let sessionId = null;
try {
  await page.goto(`${BASE}/chat`); await page.waitForTimeout(4000);
  await page.getByRole("button", { name: "添加内容" }).first().click(); await page.waitForTimeout(600);
  await page.getByRole("button", { name: /选择病历/ }).first().click(); await page.waitForTimeout(2500);
  const dlg = page.getByRole("dialog").last();
  await shot(page, "100-p2m1-picker");
  say("picker:", (await dlg.innerText()).replace(/\s+/g, " ").slice(0, 600));
  await dlg.getByRole("button", { name: /1238805/ }).first().click(); await page.waitForTimeout(2500);
  await shot(page, "101-p2m1-versions");
  say("versions:", (await dlg.innerText()).replace(/\s+/g, " ").slice(0, 400));
  await dlg.getByRole("button", { name: /固定此版/ }).first().click();
  await page.waitForURL(/\/chat\/[^/?]+/, { timeout: 30000 }); await page.waitForTimeout(4000);
  sessionId = page.url().split("/chat/")[1].split("?")[0];
  say("session:", sessionId);
  await shot(page, "102-p2m1-bound");
  say("header:", (await page.locator("header").filter({ hasText: /当前固定第/ }).first().innerText()).replace(/\s+/g, " "));
  const card = async (name) => { await page.waitForTimeout(4000); const c = page.getByRole("region", { name: "病历原始记录" }).last(); await shot(page, name);
    const t = (await c.innerText().catch(() => "")).replace(/\s+/g, " "); say(name, t.slice(0, 500)); return c; };
  await page.getByRole("button", { name: "查看概况" }).click(); await card("103-p2m1-overview");
  const alerts = await page.getByRole("alert").allInnerTexts(); if (alerts.length) say("alerts:", alerts);
  const cats = await page.getByLabel("记录类别").locator("option").allInnerTexts(); say("categories:", cats.join("、"));
  await page.getByLabel("记录类别").selectOption({ label: "检验" }).catch(() => {}); await page.getByRole("button", { name: "查看分类" }).click(); await card("104-p2m1-list");
  await page.getByLabel("搜索词").fill("体温"); await page.getByRole("button", { name: "搜索", exact: true }).click(); const sc = await card("105-p2m1-search");
  await page.getByLabel("原文页码").fill("1"); await page.getByRole("button", { name: "读原文", exact: true }).last().click(); const rc = await card("106-p2m1-read");
  const look = rc.getByRole("button", { name: /看原页/ }).first();
  if (await look.count()) { await look.click(); await page.waitForTimeout(3000); await shot(page, "107-p2m1-original");
    say("original img:", await page.locator('img[src^="blob:"]').count()); await page.keyboard.press("Escape"); await page.waitForTimeout(800); }
  await page.getByLabel("病历问题").fill("这次住院用过哪些抗菌药？"); await page.getByRole("button", { name: "发送" }).click(); await page.waitForTimeout(3000);
  await shot(page, "108-p2m1-question");
  const main = (await page.locator("body").innerText()).split("\n").filter((l) => /问答|下一步|抗菌/.test(l)).slice(-4); say("question reply:", main);
} finally { await browser.close(); }
fs.writeFileSync(`${dir}p2m1-session.txt`, sessionId || "");
if (sessionId) {
  const b = await open("prp_member_b");
  await b.page.goto(`${BASE}/chat`); await b.page.waitForTimeout(2000);
  for (const path of [`/api/v1/chat/sessions/${sessionId}`, `/api/v1/chat/sessions/${sessionId}/patient-record`, `/api/v1/chat/sessions/${sessionId}/patient-record/messages`]) {
    const r = await b.page.evaluate(async (p) => { const t = localStorage.getItem("auth_token"); const r = await fetch(p, { headers: { Authorization: `Bearer ${t}` } }); return r.status; }, path);
    say("B", path.replace(sessionId, "<id>"), r);
  }
  await b.browser.close();
}

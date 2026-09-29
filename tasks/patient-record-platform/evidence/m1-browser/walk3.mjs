// M1 验收第三段：详情页阅读 → 作废 / 恢复 → 列表 → 各角色权限。
import fs from "node:fs";
import { open, shot, BASE } from "./lib.mjs";
const eid = process.argv[2];
const dir = new URL(".", import.meta.url).pathname;
const txt = async (page, name) => fs.writeFileSync(`${dir}${name}.txt`, await page.locator("body").innerText());

{
  const { browser, page } = await open("prp_member_a");
  if (process.env.SKIP_READ !== "1") {
  await page.goto(`${BASE}/patient-records/${eid}`);
  await page.waitForTimeout(5000);
  await shot(page, "20-detail"); await txt(page, "20-detail");
  const next = page.getByRole("button", { name: "下一页" });
  if (await next.count()) {
    await next.first().click(); await page.waitForTimeout(2000); await shot(page, "21-detail-p2");
    const inp = page.locator('input[type="number"], input[inputmode="numeric"]').first();
    await inp.fill("28"); await page.getByRole("button", { name: "跳转" }).first().click();
    await page.waitForTimeout(2500); await shot(page, "22-detail-p28");
    await page.keyboard.press("ArrowRight"); await page.waitForTimeout(2000); await shot(page, "23-detail-arrow");
  }
  }
  // 列表
  await page.goto(`${BASE}/patient-records`); await page.waitForTimeout(3000);
  await shot(page, "24-list"); await txt(page, "24-list");
  // 作废整条病历：从详情页操作菜单
  await page.goto(`${BASE}/patient-records/${eid}`); await page.waitForTimeout(4000);
  const menu = page.getByRole("button", { name: "操作", exact: true }).first();
  await menu.click(); await page.waitForTimeout(800); await shot(page, "25-menu");
  const voidItem = page.getByRole("menuitem", { name: /作废/ }).first();
  if (await voidItem.count()) { await voidItem.click(); } else { await page.getByText(/作废这份病历|作废病历/).first().click(); }
  await page.waitForTimeout(800); await shot(page, "26-void-dialog"); await txt(page, "26-void-dialog");
  await page.getByRole("button", { name: /确认作废/ }).click();
  await page.waitForTimeout(3000); await shot(page, "27-voided-detail");
  await page.goto(`${BASE}/patient-records`); await page.waitForTimeout(3000); await shot(page, "28-list-after-void");
  await browser.close();
}

// 其他角色
for (const [user, tag] of [["prp_member_b", "30-member-b"], ["prp_viewer", "31-viewer"], ["prp_chatfirst", "32-chatfirst"], ["prp_admin", "33-admin"]]) {
  const { browser, page } = await open(user);
  await page.goto(`${BASE}/patient-records`); await page.waitForTimeout(3000);
  await shot(page, `${tag}-list`); await txt(page, `${tag}-list`);
  await page.goto(`${BASE}/patient-records/${eid}`); await page.waitForTimeout(3000);
  await shot(page, `${tag}-detail`); await txt(page, `${tag}-detail`);
  await browser.close();
}

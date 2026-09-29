// 诊断：重新打开上传页，记录身份候选接口的真实返回。
import { open, shot, BASE } from "./lib.mjs";
const id = process.argv[2];
const { browser, page } = await open("prp_member_a");
page.on("response", async (r) => {
  if (r.url().includes("identity-candidates")) {
    let body = ""; try { body = (await r.text()).slice(0, 160); } catch {}
    console.log("resp", r.status(), r.request().method(), body.replace(/\s+/g, " "));
  }
});
await page.goto(`${BASE}/patient-records/uploads/${id}`);
await page.waitForTimeout(8000);
await shot(page, "05-identity-reload");
await browser.close();

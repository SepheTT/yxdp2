// 选中候选号码，新建一次就诊。用法：node walk13-new.mjs <user> <uploadId> <值正则>...
import { open, BASE } from "./lib.mjs";
const [user, uploadId, ...values] = process.argv.slice(2);
const { browser, page } = await open(user);
page.on("response", async (r) => { if (/identity-confirmation/.test(r.url())) console.log("resp", r.status(), (await r.text()).slice(0, 160)); });
await page.goto(`${BASE}/patient-records/uploads/${uploadId}`); await page.waitForTimeout(6000);
for (const v of values) await page.getByRole("radio", { name: new RegExp(v) }).first().check().catch((e) => console.log("radio", v, e.message.slice(0, 60)));
await page.getByText("新建一次就诊").click(); await page.waitForTimeout(1000);
await page.getByRole("button", { name: /确认并进入病历/ }).click(); await page.waitForTimeout(7000);
console.log("url:", page.url());
await browser.close();

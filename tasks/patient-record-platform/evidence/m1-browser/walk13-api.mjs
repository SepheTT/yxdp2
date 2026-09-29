// 以指定账号在浏览器会话里调用病历接口（只读或用于拒绝验证）。用法：node walk13-api.mjs <user> <METHOD> <path> [jsonBody]
import { open, BASE } from "./lib.mjs";
const [user, method, path, body] = process.argv.slice(2);
const { browser, page } = await open(user);
await page.goto(`${BASE}/patient-records`); await page.waitForTimeout(2500);
const res = await page.evaluate(async ({ method, path, body }) => {
  const token = localStorage.getItem("auth_token") || "";
  const r = await fetch(path, { method, credentials: "include",
    headers: { "Content-Type": "application/json", ...(token ? { Authorization: `Bearer ${token}` } : {}) },
    body: body || undefined });
  return { status: r.status, text: (await r.text()).slice(0, 200000) };
}, { method, path, body });
console.log(res.status); console.log(res.text);
await browser.close();

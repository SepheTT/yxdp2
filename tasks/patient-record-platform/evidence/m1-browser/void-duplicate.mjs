// 开发环境清理：作废早先重复上传、尚未确认身份的 119 页样例（可恢复）。
import { open, BASE } from "./lib.mjs";
const [versionId, revision] = process.argv.slice(2);
const { browser, page } = await open("prp_member_a");
const result = await page.evaluate(async ([id, rev]) => {
  const r = await fetch(`/api/v1/patient-records/versions/${id}/void`, { method: "POST",
    headers: { "Content-Type": "application/json", Authorization: `Bearer ${localStorage.getItem("auth_token")}` },
    body: JSON.stringify({ revision: Number(rev) }) });
  return { status: r.status, body: (await r.text()).slice(0, 200) };
}, [versionId, revision]);
console.log(result);
await browser.close();

// 排查：用相同 client_message_id 重发 Q03，记录收到的每一行与是否正常结束（60 秒超时）。
import { open, BASE } from '../../m1-browser/lib.mjs';
const [sid] = process.argv.slice(2);
const { browser, page } = await open('prp_member_a');
await page.goto(`${BASE}/patient-records`);
const r = await page.evaluate(async ({ sid }) => {
  const t = localStorage.getItem('auth_token'); const ac = new AbortController(); setTimeout(() => ac.abort(), 60000);
  const lines = []; let ended = false;
  try {
    const r = await fetch(`/api/v1/chat/sessions/${sid}/messages`, { method: 'POST', signal: ac.signal, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${t}` },
      body: JSON.stringify({ content: '手术当天开始的长期医嘱都有哪些？相同内容另起一行的也请分别列出。', client_message_id: 'm2-dev-Q03', patient_record_binding_revision: 1 }) });
    const reader = r.body.getReader(); const dec = new TextDecoder();
    for (;;) { const { value, done } = await reader.read(); if (done) { ended = true; break; } lines.push(dec.decode(value).slice(0, 200)); }
    return { status: r.status, ended, n: lines.length, head: lines.slice(0, 3), tail: lines.slice(-2) };
  } catch (e) { return { error: String(e), ended, n: lines.length, head: lines.slice(0, 3), tail: lines.slice(-2) }; }
}, { sid });
console.log(JSON.stringify(r, null, 1));
await browser.close();

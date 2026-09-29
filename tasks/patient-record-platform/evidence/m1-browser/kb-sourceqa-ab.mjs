// Main-chat Source QA A/B check (merge verification). Usage:
//   node kb-sourceqa-ab.mjs upload            -> upload the notice PDF to the isolated KB and wait for indexing
//   node kb-sourceqa-ab.mjs ask <label>       -> ask fixed questions in enhanced Source QA mode, save to kb-ab-<label>.json
import fs from 'node:fs';
import { open, BASE, OUT } from './lib.mjs';
const PDF = '/Users/ryan/Documents/dev/vscodeprjs/yxdp2/docs/关于开展医疗质量安全核心制度相关指标信息化监测工作的通知-新.pdf';
const TITLE = '关于开展医疗质量安全核心制度相关指标信息化监测工作的通知-新.pdf';
const QUESTIONS = [
  '“患者入院8小时内查房率”的计算公式是什么？它的分母定义是怎么写的？两处是否一致？',
  '这份通知是哪天发布的？文件要求多久把信息同步到省医疗管理监测系统一次？',
  '“患者入院48小时内转科率”的纳入标准和排除标准分别是什么？',
];
const [, , cmd, label = 'run'] = process.argv;
const { browser, page } = await open('prp_admin');
await page.goto(`${BASE}/`);
const call = (method, path, body) => page.evaluate(async ({ method, path, body }) => {
  const t = localStorage.getItem('auth_token');
  const r = await fetch('/api/v1' + path, { method, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${t}` }, body: body ? JSON.stringify(body) : undefined });
  const text = await r.text(); let data; try { data = JSON.parse(text); } catch { data = text; } return { status: r.status, data };
}, { method, path, body });
const listDocs = async () => { const r = await call('GET', '/kb/documents'); const p = r.data?.data ?? r.data; return Array.isArray(p) ? p : (p?.items || []); };
try {
  if (cmd === 'upload') {
    let doc = (await listDocs()).find((d) => (d.doc_title || d.title || '').includes('核心制度'));
    if (!doc) {
      const b64 = fs.readFileSync(PDF).toString('base64');
      const up = await page.evaluate(async ({ b64, name }) => {
        const bytes = Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
        const fd = new FormData(); fd.append('files', new File([bytes], name, { type: 'application/pdf' })); fd.append('doc_type', 'policy');
        const r = await fetch('/api/v1/kb/documents', { method: 'POST', headers: { Authorization: `Bearer ${localStorage.getItem('auth_token')}` }, body: fd });
        return { status: r.status, text: (await r.text()).slice(0, 500) };
      }, { b64, name: TITLE });
      console.log('upload', up.status, up.text);
    }
    for (let i = 0; i < 120; i++) {
      doc = (await listDocs()).find((d) => (d.doc_title || d.title || '').includes('核心制度'));
      if (doc) console.log(new Date().toISOString(), doc.doc_id, doc.parse_status, doc.index_status, doc.availability_state, doc.is_searchable);
      if (doc && ['indexed', 'ready', 'completed', 'succeeded', 'success'].includes(String(doc.index_status))) break;
      await page.waitForTimeout(15000);
    }
  } else if (cmd === 'ask') {
    const out = [];
    for (const q of QUESTIONS) {
      const s = await call('POST', '/chat/sessions', { title: `KB AB ${label}` });
      const sid = s.data.session_id || s.data.data?.session_id;
      const start = Date.now();
      const sent = await page.evaluate(async ({ sid, q }) => {
        const r = await fetch(`/api/v1/chat/sessions/${sid}/messages`, { method: 'POST', headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${localStorage.getItem('auth_token')}` },
          body: JSON.stringify({ content: q, client_message_id: `kbab-${Date.now()}`, source_qa_mode: 'enhanced' }) });
        const reader = r.body?.getReader(); let txt = '';
        if (reader) { const dec = new TextDecoder(); for (;;) { const { done, value } = await reader.read(); if (done) break; txt += dec.decode(value); } }
        return { status: r.status, tail: txt.slice(-300) };
      }, { sid, q });
      let answer = null;
      for (let i = 0; i < 60 && !answer; i++) {
        const d = await call('GET', `/chat/sessions/${sid}`);
        const msgs = (d.data?.data ?? d.data)?.messages || [];
        answer = msgs.filter((m) => m.role === 'assistant' && m.artifact_json).map((m) => { try { return JSON.parse(m.artifact_json); } catch { return m.artifact_json; } }).pop() || null;
        if (!answer) await page.waitForTimeout(5000);
      }
      const sq = answer?.source_qa || answer;
      out.push({ question: q, session_id: sid, http: sent.status, seconds: Math.round((Date.now() - start) / 1000),
        status: sq?.status, mode: sq?.mode, publication_outcome: sq?.publication_outcome, body: sq?.body || sq?.body_markdown, raw_tail: answer ? undefined : sent.tail });
      console.log(label, sent.status, sq?.status, sq?.publication_outcome, Math.round((Date.now() - start) / 1000), 's');
    }
    fs.writeFileSync(`${OUT}kb-ab-${label}.json`, JSON.stringify(out, null, 1));
  }
} finally { await browser.close(); }

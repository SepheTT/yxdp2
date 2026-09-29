// 阶段 2 M2 真实运行：6 道开发题，每题新建病历会话并绑定固定版本，照原文提问，记录流式结果与耗时。
// 用法：node run-dev6.mjs   输出 ./results/<QID>.json（含答案、清单；原文仅在私有录制中）
import fs from 'node:fs';
import { validateEnhancedAudit } from './enhanced-audit.mjs';
import { open, BASE } from '../../m1-browser/lib.mjs';
const QF = JSON.parse(fs.readFileSync(new URL('../../../evaluation/phase2/questions-v2.json', import.meta.url))); const Q = Array.isArray(QF) ? QF : QF.questions;
const VER = { s1: ['89114c3d-dfdc-44f8-85e1-cf91d5a6c576', '4f2d10ca-71a4-4c76-90a3-e3aae6fd8823'],
  s4: ['f7a34229-41e9-47e2-940f-983311cc393c', '9f89575d-cac2-46bf-9f61-7c88a581281e'],
  s5: ['59463571-b047-492c-b0ea-b82e3768d6f9', '9542cb05-3e08-4009-be48-9bff945c23f6'],
  s2: ['385a258f-54e9-4e60-9d75-4014b242968a', 'fa25d58b-b212-4fa5-bd70-055359418865'],
  s3: ['aab07e27-14aa-4ac0-afd3-6cb459a216f1', '668c8462-31ab-481b-8038-4d56790549b5'] };
// ALLOW_HOLDOUT=1 仅用于正式验收；RUN_TAG 区分第几次运行。
const ALLOW_HOLDOUT = process.env.ALLOW_HOLDOUT === '1'; const RUN_TAG = process.env.RUN_TAG || '';
const IDS = process.argv[2] === 'electronic'
  ? Q.filter(q => /^Q(?:0[1-9]|1[0-9]|2[0-4])$/.test(q.id)).map(q => q.id)
  : process.argv[2] === 'all' ? Q.map(q => q.id) : (process.argv[2] || 'Q03,Q06,Q09,Q14,Q18,Q20').split(',');
if (process.argv[2] === 'electronic' && IDS.length !== 24) throw new Error('Expected exactly Q01–Q24');
const EXPECT_ENGINE = process.env.EXPECT_ENGINE;
const EXPECT_ENHANCED = process.env.EXPECT_ENHANCED === '1';
const out = new URL(process.env.OUT_DIR || './results/', import.meta.url).pathname; fs.mkdirSync(out, { recursive: true });
const { browser, page } = await open('prp_member_a');
await page.goto(`${BASE}/patient-records`);
const call = (method, path, body) => page.evaluate(async ({ method, path, body }) => {
  const t = localStorage.getItem('auth_token');
  const r = await fetch('/api/v1' + path, { method, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${t}` }, body: body ? JSON.stringify(body) : undefined });
  const text = await r.text(); let data; try { data = JSON.parse(text); } catch { data = text; } return { status: r.status, data };
}, { method, path, body });
try {
  for (const id of IDS) {
    const q = Q.find((x) => x.id === id); if (!q || (q.split !== 'dev' && !ALLOW_HOLDOUT)) { console.log(id, 'not dev, skip'); continue; }
    const [eid, vid] = VER[q.sample];
    const s = await call('POST', '/chat/sessions', { title: `M2 ${id}`, session_type: 'patient_record' });
    const sid = s.data.session_id || s.data.data?.session_id;
    const b = await call('PUT', `/chat/sessions/${sid}/patient-record`, { encounter_id: eid, version_id: vid, revision: 0 });
    const rev = b.data.revision || b.data.data?.revision || 1;
    const t0 = Date.now();
    const stream = await page.evaluate(async ({ sid, content, rev, cmid }) => {
      const t = localStorage.getItem('auth_token'); const start = Date.now(); let first = null; const parts = []; const ac = new AbortController(); setTimeout(() => ac.abort(), 420000); let lastAt = 0; let nlines = 0; let ended = false;
      const r = await fetch(`/api/v1/chat/sessions/${sid}/messages`, { method: 'POST', signal: ac.signal, headers: { 'Content-Type': 'application/json', Authorization: `Bearer ${t}` },
        body: JSON.stringify({ content, client_message_id: cmid, patient_record_binding_revision: rev }) });
      const reader = r.body.getReader(); const dec = new TextDecoder(); let buf = '';
      try { for (;;) { const { value, done } = await reader.read(); if (done) { ended = true; break; } lastAt = Date.now() - start; buf += dec.decode(value, { stream: true });
        let i; while ((i = buf.indexOf('\n')) >= 0) { const line = buf.slice(0, i); buf = buf.slice(i + 1);
          if (line.startsWith('2:')) { if (first === null) first = Date.now() - start; try { parts.push(...JSON.parse(line.slice(2))); } catch {} } else if (line) parts.push({ raw: line.slice(0, 300) }); nlines++; } } } catch (e) { parts.push({ raw: 'ABORT ' + String(e) }); }
      return { status: r.status, first_progress_ms: first, total_ms: Date.now() - start, ended, last_chunk_ms: lastAt, nlines, parts };
    }, { sid, content: q.question, rev, cmid: `m2-dev-${id}-${Date.now()}` });
    const result = stream.parts.filter((p) => p.type === 'patient_record_result').pop() || null;
    const actual = result?.result || result || {};
    const progress = stream.parts.filter((p) => p.type === 'patient_record_progress').map((p) => p.step || p.stage || p.status);
    fs.writeFileSync(out + `${id}${RUN_TAG ? '-' + RUN_TAG : ''}.json`, JSON.stringify({ id, sample: q.sample, session_id: sid, http: stream.status, ended: stream.ended, last_chunk_ms: stream.last_chunk_ms, nlines: stream.nlines, first_progress_ms: stream.first_progress_ms, total_ms: stream.total_ms, progress, result, other: stream.parts.filter((p) => !p.type).slice(0, 5) }, null, 1));
    if (EXPECT_ENGINE && (actual.engine || 'six_step') !== EXPECT_ENGINE) throw new Error(`Unexpected engine ${actual.engine || 'six_step'} for ${id}`);
    if (EXPECT_ENGINE === 'source_qa' && actual.model_name !== 'qwen3.8-27b') throw new Error(`Unexpected trial model for ${id}`);
    if (EXPECT_ENHANCED) {
      // Model pinning is a hard stop; any other audit gap on a failed run is a
      // result to score and report, not a reason to abort the whole batch.
      if ((actual.steps || []).some((s) => s.model !== 'qwen3.8-27b' || s.thinking !== 'disabled'))
        throw new Error(`Invalid model on run ${id}`);
      // Audit shape drifts with new publication states; record it, never abort the batch.
      try { validateEnhancedAudit(actual, id); } catch (e) { console.log('AUDIT', id, e.message); }
    }
    const r = result || {}; const res = r.result || r;
    console.log(id, q.sample, 'http', stream.status, 'first', stream.first_progress_ms, 'ms total', Math.round((Date.now() - t0) / 1000), 's status', res.status, 'facts', (res.facts || res.answer_facts || []).length);
  }
} finally { await browser.close(); }

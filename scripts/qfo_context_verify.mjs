// Verify existing captures only. This does not score medical correctness.
import fs from 'node:fs';
import { createHash } from 'node:crypto';
const [capturePath, historyPath, wirePath] = process.argv.slice(2);
const capture = JSON.parse(fs.readFileSync(capturePath, 'utf8'));
const history = JSON.parse(fs.readFileSync(historyPath, 'utf8'));
const hash = value => createHash('sha256').update(value).digest('hex');
const decoded = value => typeof value === 'string' ? JSON.parse(value) : value;
const canonical = value => JSON.stringify(value, (_, v) => v && !Array.isArray(v) && typeof v === 'object'
  ? Object.fromEntries(Object.keys(v).sort().map(k => [k, v[k]])) : v);
const events = wirePath ? fs.readFileSync(wirePath, 'utf8').trim().split('\n').map(line => {
  const colon = line.indexOf(':');
  try { return [line.slice(0, colon), JSON.parse(line.slice(colon + 1))]; } catch { return []; }
}) : [];
const records = [];
for (const session of capture.sessions.filter(s => history.messages.some(m => s.messages.some(db => db.message_id === m.id)))) {
  for (const run of session.runs) {
    const finalizer = run.finalizers?.[0];
    if (!finalizer) { records.push({run_id:run.run_id, verified:false, missing:['finalizer']}); continue; }
    const message = session.messages.find(m => m.role === 'assistant' && m.message_type === 'text'
      && hash(m.content) === finalizer.final_text_hash);
    const item = history.messages.find(m => m.id === message?.message_id);
    const artifact = message ? decoded(message.artifact_json) : null;
    const publications = artifact?.composable_evidence_publications || [];
    const reviewed = run.receipts.filter(r => r.args_json.action === 'review' && r.result_json.status === 'success')
      .map(r => r.result_json.publication_result?.publication).filter(Boolean);
    const runOnWire = events.some(([tag, value]) => tag === '2' && Array.isArray(value)
      && value.some(v => v.runId === run.run_id));
    const wireText = events.filter(([tag]) => tag === '0').map(([,text]) => text).join('');
    const checks = {
      formal_message_present: !!message,
      finalizer_text_hash: !!message && hash(message.content) === finalizer.final_text_hash,
      finalizer_artifact_same: !!artifact && canonical(artifact) === canonical(finalizer.artifact_projection_json),
      review_to_db_same: publications.length > 0 && publications.every(p => reviewed.some(r => canonical(r) === canonical(p))),
      history_body_same: !!item && item.content === message?.content,
      history_publications_same: !!item && canonical(item.controlledExcerptPublications) === canonical(publications),
      qualified_completion: run.completions?.some(c => c.qualified === true) === true,
      network_text_same: runOnWire ? wireText === message?.content : null,
    };
    records.push({session_id:session.session_id, run_id:run.run_id, message_id:message?.message_id,
      checks, verified:Object.values(checks).every(v => v !== false),
      not_verified:runOnWire ? [] : ['original network stream not captured for this run'],
      medical_correctness:'not assessed by this script', publication_hashes:publications.map(p=>p.publication_hash),
      input_bytes:run.rounds.map(r=>r.response_json.input_bytes),
      actions:run.receipts.map(r=>({action:r.args_json.action,status:r.result_json.status})),
    });
  }
}
console.log(JSON.stringify(records, null, 2));
if (records.some(r => !r.verified)) process.exitCode = 1;

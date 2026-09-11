// Offline same-object check. Select is quotation, not semantic Review success.
import fs from 'node:fs';
import {createHash} from 'node:crypto';
const [captureFile, historyFile, wireFile, runId] = process.argv.slice(2);
const capture = JSON.parse(fs.readFileSync(captureFile));
const history = JSON.parse(fs.readFileSync(historyFile));
const wire = fs.readFileSync(wireFile, 'utf8').split('\n').map(line => {
  try {return [line.split(':', 1)[0], JSON.parse(line.slice(line.indexOf(':') + 1))];}
  catch {return [];}
});
const canonical = obj => JSON.stringify(obj, (_,v) => v && typeof v === 'object' && !Array.isArray(v)
  ? Object.fromEntries(Object.keys(v).sort().map(k=>[k,v[k]])) : v);
const decode = v => typeof v === 'string' ? JSON.parse(v) : v;
const hash = text => createHash('sha256').update(text).digest('hex');
const session = capture.sessions.find(s => s.runs.some(r => r.run_id === runId));
const run = session?.runs.find(r => r.run_id === runId);
const finalizer = run?.finalizers?.[0];
const message = finalizer && session.messages.find(m => m.role === 'assistant' && m.message_type === 'text'
  && hash(m.content) === finalizer.final_text_hash);
const item = history.messages.find(m=>m.id === message?.message_id);
const artifact = message && decode(message.artifact_json);
const publications = artifact?.composable_evidence_publications || [];
const accepted = run?.receipts.filter(r => ['review','select'].includes(r.args_json.action)
  && r.result_json.status === 'success' && r.result_json.local_completion === true)
  .map(r=>({action:r.args_json.action,publication:r.result_json.publication_result?.publication})) || [];
const checks = {
  single_finalizer: run?.finalizers?.length === 1,
  successful_terminal: run?.terminal?.status === 'success',
  qualified_completion: run?.completions?.some(c=>c.qualified === true) === true,
  finalizer_body: !!message && message.content === finalizer.final_text,
  finalizer_artifact: !!artifact && canonical(artifact) === canonical(finalizer.artifact_projection_json),
  admitted_publications: publications.length > 0 && publications.length === accepted.length
    && publications.every(p=>accepted.some(a=>canonical(a.publication) === canonical(p))),
  history_body: !!item && item.content === message.content,
  history_publications: !!item && canonical(item.controlledExcerptPublications) === canonical(publications),
  wire_run: wire.some(([tag,v])=>tag === '2' && Array.isArray(v) && v.some(e=>e.runId === runId)),
  wire_body: !!message && wire.filter(([tag])=>tag === '0').map(([,v])=>v).join('') === message.content,
};
console.log(JSON.stringify({runId,messageId:message?.message_id,checks,
  publicationHashes:publications.map(p=>p.publication_hash),
  admissionActions:accepted.map(a=>a.action),
  scope:'Publication identity only; no medical quality, relevance, completeness or deduplication score.',
  verified:Object.values(checks).every(Boolean)},null,2));
if (!Object.values(checks).every(Boolean)) process.exitCode=1;

// Offline stored-message replay, NOT a provider request or semantic evaluation.
import fs from 'node:fs';
import { pathToFileURL } from 'node:url';
import path from 'node:path';
const [capture, beforePath, afterPath] = process.argv.slice(2);
// Use the same installed dependencies for both versions without changing the
// clean historical worktree. Only relative import locations are relocated.
const baseline = fs.readFileSync(beforePath, 'utf8').replace(/from (["'])(\.\.?\/[^"']+)\1/g,
  (_, quote, relative) => `from ${quote}${pathToFileURL(path.resolve(path.dirname(afterPath), relative))}${quote}`);
const before = await import(`data:text/javascript;base64,${Buffer.from(baseline).toString('base64')}`);
const after = await import(pathToFileURL(afterPath));
const input = JSON.parse(fs.readFileSync(capture, 'utf8'));
const size = x => Buffer.byteLength(JSON.stringify(x));
const records = [];
for (const session of input.sessions) {
  const messages = [];
  for (const entry of session.entries) {
    const message = entry.payload.message;
    if (!message) continue;
    if (message.role === 'assistant') {
      const payload = { context: { systemPrompt: '', tools: [], messages: structuredClone(messages) } };
      const active = before.stripCompletedComposableQfoHistory(payload);
      const old = before.compactActiveControlledToolHistory(active);
      const fixed = after.compactActiveControlledToolHistory(active);
      records.push({ session_id: session.session_id, before_seq: entry.seq,
        layer: 'reconstructed persisted message context only; excludes original prompt/tools/options',
        old_bytes: size(old), fixed_bytes: size(fixed),
        error: message.errorMessage ?? null,
        idempotent: JSON.stringify(after.compactActiveControlledToolHistory(fixed)) === JSON.stringify(fixed),
        durable_messages_unchanged: JSON.stringify(payload.context.messages) === JSON.stringify(messages) });
    }
    messages.push(message);
  }
}
console.log(JSON.stringify(records, null, 2));

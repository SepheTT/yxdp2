// Reader-facing text for the "哪里需要改" controls: no internal source markers, and the
// author's own sentences to pick from when writing a change by hand.

const REF = "[PBRFSE]\\d{1,6}(?:\\s*[、,，;；/／]\\s*[PBRFSE]\\d{1,6})*";
const MARKERS = new RegExp(`【出处[：:][^】]*】|[（(]\\s*(?:依据|见原文|见出处|出处)?\\s*[：:]?\\s*${REF}\\s*[）)]|\\[\\s*${REF}\\s*\\]`, "g");

/** A result unit as the reader sees it: source markers and list bullets removed. */
export function readableUnitText(text: string, limit = 85) {
  const plain = text.replace(MARKERS, "").replace(/^\s*(?:[-*+]|\d+[.、])\s+/gm, "").replace(/\s+/g, " ").trim();
  return plain.length > limit ? plain.slice(0, limit) + "…" : plain;
}

/** Sentences of the work description, with any separately kept spans (for example a part's
 * original wording) offered whole, so a hand-written change can start from an exact original. */
export function authorSentences(text: string, spans: string[] = []) {
  const kept = spans.map(span => span.trim()).filter(span => span && text.includes(span));
  const sentences = text.split(/(?<=[。！？])|\r?\n/).map(part => part.trim()).filter(Boolean);
  return [...new Set([...kept, ...sentences])];
}

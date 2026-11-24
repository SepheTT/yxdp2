import { Fragment, type ReactNode } from "react";
import ReactMarkdown from "react-markdown";
import { codePointParts } from "@/lib/patient-record-location";
import { HIS_FIELD_LABELS } from "@/lib/record-field-labels";

function parseStructuredText(text: string): object | null {
  if (!/^\s*[\[{]/.test(text)) return null;
  try {
    const value: unknown = JSON.parse(text);
    return value !== null && typeof value === "object" ? value : null;
  } catch {
    return null;
  }
}

function JsonSnapshotText({ text, fields, start, end }: {
  text: string; fields: Record<string, unknown>; start: number; end: number;
}) {
  const tokens = [...text.matchAll(/"(?:[^"\\]|\\.)*"|[{}\[\]:,]|-?\d+(?:\.\d+)?(?:[eE][+-]?\d+)?|true|false|null/g)];
  const positions = new Map<string, RegExpMatchArray[]>();
  let depth = 0;
  for (const [index, token] of tokens.entries()) {
    if (token[0] === "{" || token[0] === "[") depth++;
    else if (token[0] === "}" || token[0] === "]") depth--;
    else if (token[0] === ":" && depth === 1) {
      const key = JSON.parse(tokens[index - 1][0]) as string;
      const matches = positions.get(key) ?? [];
      matches.push(tokens[index + 1]);
      positions.set(key, matches);
    }
  }
  const rows = Object.entries(fields).flatMap(([key, field]) => {
    if (!Object.prototype.hasOwnProperty.call(HIS_FIELD_LABELS, key) ||
        (typeof field !== "string" && typeof field !== "number") ||
        (typeof field === "string" && parseStructuredText(field))) return [];
    const matches = positions.get(key);
    if (matches?.length !== 1) return [];
    const token = matches[0];
    const isString = typeof field === "string";
    const original = isString ? token[0].slice(1, -1) : token[0];
    const offset = Array.from(text.slice(0, token.index! + (isString ? 1 : 0))).length;
    const left = Math.max(0, start - offset);
    const right = Math.min(Array.from(original).length, end - offset);
    const parts = left < right && original === String(field)
      ? codePointParts(original, left, right) : [String(field), "", ""];
    return [{ key, parts, fieldMark: left < right && original !== String(field) }];
  });
  return rows.length ? <dl className="space-y-1 break-words" aria-label="冻结原文">
    {rows.map(({ key, parts: [before, match, after], fieldMark }) => <div key={key} className="flex gap-2">
      <dt className="font-medium">{HIS_FIELD_LABELS[key]}</dt>
      <dd className="whitespace-pre-wrap">{fieldMark ? <mark title="定位到字段">{before}</mark> : <>{before}{match ? <mark>{match}</mark> : null}{after}</>}</dd>
    </div>)}
  </dl> : <p>这段原文暂无法直接阅读。</p>;
}

function quotedOffset(raw: string, decoded: string, offset: number): number | undefined {
  // A citation boundary in the middle of a JSON escape cannot be highlighted precisely.
  const prefix = Array.from(raw).slice(0, Math.max(0, offset)).join("");
  try {
    const unescaped = JSON.parse('"' + prefix + '"') as string;
    const length = Array.from(unescaped).length;
    return Array.from(decoded).slice(0, length).join("") === unescaped ? length : undefined;
  } catch {
    return undefined;
  }
}

export function SnapshotText({ text, start: requestedStart = 0, end: requestedEnd = 0 }: {
  text: string; start?: number; end?: number;
}) {
  // Validate the full range against the frozen raw text before decoding or slicing it.
  const validRange = Number.isInteger(requestedStart) && Number.isInteger(requestedEnd)
    && requestedStart >= 0 && requestedEnd > requestedStart && requestedEnd <= Array.from(text).length;
  const start = validRange ? requestedStart : 0;
  const end = validRange ? requestedEnd : 0;
  if (text.trimStart().startsWith('"')) {
    try {
      const decoded: unknown = JSON.parse(text);
      if (typeof decoded === "string") {
        const rawStart = Array.from(text.slice(0, text.indexOf('"') + 1)).length;
        const raw = text.trim().slice(1, -1);
        const decodedStart = quotedOffset(raw, decoded, start - rawStart);
        const decodedEnd = quotedOffset(raw, decoded, end - rawStart);
        return decodedStart === undefined || decodedEnd === undefined ? <SnapshotText text={decoded} />
          : <SnapshotText text={decoded} start={decodedStart} end={decodedEnd} />;
      }
    } catch { /* The quote is part of ordinary prose. */ }
  }
  const parsed = parseStructuredText(text);
  if (parsed) {
    if (Array.isArray(parsed) || !Object.keys(parsed).length) return <p>这段原文暂无法直接阅读。</p>;
    return <JsonSnapshotText text={text} fields={parsed as Record<string, unknown>} start={start} end={end} />;
  }
  const mark = ([before, match, after]: string[]) => <>{before}{match && <mark>{match}</mark>}{after}</>;
  const lines = text.split("\n").map(line => ({
    line,
    heading: /^ {0,3}#{1,6}[ \t]+(?=\S)/.exec(line),
    // A sign followed by a number is ambiguous in clinical prose. Keep it as original text.
    bullet: /^[ \t]*[-*+][ \t]+(?=\S)(?![.．]?\p{Decimal_Number})/u.exec(line),
  }));
  const blocks: ReactNode[] = [];
  let fields: ReactNode[][] = [];
  const flushFields = () => {
    if (!fields.length) return;
    blocks.push(<ul key={blocks.length}>{fields.map((field, index) => <li key={index}>{field}</li>)}</ul>);
    fields = [];
  };

  let offset = 0;
  for (const [index, {line, heading, bullet}] of lines.entries()) {
    const next = lines[index + 1];
    const inList = !!bullet || fields.length > 0;
    const inlineNewline = next && !heading && (!inList || !(next.heading || next.bullet));
    const prefix = (heading ?? bullet)?.[0].length ?? 0;
    const length = Array.from(line).length;
    const lineEnd = offset + length;
    const left = Math.max(0, start - offset - prefix);
    const right = Math.min(length + (inlineNewline ? 1 : 0), end - offset) - prefix;
    const visible = line.slice(prefix) + (inlineNewline ? "\n" : "");
    const content = right > left ? mark(codePointParts(visible, left, right)) : visible;
    // Block elements already supply the visual break. Mark its original character when selected.
    const blockNewline = next && !inlineNewline && start <= lineEnd && end > lineEnd
      ? <mark className="whitespace-normal">{"\n"}</mark> : null;
    offset = lineEnd + 1;

    if (heading) {
      flushFields();
      blocks.push(<Fragment key={blocks.length}><h5>{content}</h5>{blockNewline}</Fragment>);
    } else if (bullet) {
      fields.push([<Fragment key={index}>{content}{blockNewline}</Fragment>]);
    } else if (fields.length) {
      fields[fields.length - 1].push(<Fragment key={index}>{content}{blockNewline}</Fragment>);
    } else {
      blocks.push(<Fragment key={blocks.length}>{content}</Fragment>);
    }
  }
  flushFields();
  return <div className="break-words whitespace-pre-wrap leading-7" aria-label="冻结原文">{blocks}</div>;
}

export function RecordExcerpt({ text, highlighted, format = 'markdown' }: {
  text: string; highlighted: boolean; format?: 'markdown' | 'record-fields';
}) {
  return <div
    data-highlighted-excerpt={highlighted || undefined}
    className={`prose prose-sm max-w-none whitespace-normal break-words dark:prose-invert prose-headings:text-sm [&_p]:whitespace-pre-wrap [&_pre]:overflow-x-auto${highlighted ? " rounded-md bg-yellow-200/30 px-3 py-2" : ""}`}
  >
    {format === 'record-fields' ? <SnapshotText text={text} /> : <ReactMarkdown components={{
      a: ({ children }) => <>{children}</>,
      img: ({ alt }) => <>{alt}</>,
      p: ({ children }) => <p>{highlighted ? <mark className="bg-transparent text-inherit">{children}</mark> : children}</p>,
    }}>{text}</ReactMarkdown>}
  </div>;
}

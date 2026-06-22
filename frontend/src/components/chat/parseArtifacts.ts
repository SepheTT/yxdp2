/**
 * Parse message content into text and artifact segments.
 *
 * Safety rules:
 * - Only recognizes exactly 1 open + 1 close <artifact> pair
 * - Attribute order: type before optional title (strict regex)
 * - Unknown type → artifactType="code"
 * - Content > 50k chars → treated as text
 * - Multiple artifacts or malformed → entire content as text
 */

export type MessageSegment =
  | { type: "text"; content: string }
  | {
      type: "artifact";
      artifactType: string;
      title: string;
      content: string;
      complete: boolean;
      /** Optional artifact id — live path sets a temp "live-<msgId>-0" id; persisted path sets the real id. */
      artifactId?: string;
    };

// Live client parsing intentionally rejects unknown attributes. Persisted
// artifacts are normalized by the backend into this canonical type/title form.
const ARTIFACT_RE =
  /<artifact\s+type="([^"]+)"(?:\s+title="([^"]*)")?>([\s\S]*?)<\/artifact>/;

const OPEN_RE = /<artifact\s/g;
const CLOSE_STR = "</artifact>";
const MAX_ARTIFACT_CHARS = 50_000;
// v5: whitelist aligned with backend chat_artifact_service._KNOWN_TYPES
const KNOWN_TYPES = new Set(["markdown", "html", "code", "text"]);

export function parseMessageSegments(content: string): MessageSegment[] {
  // Count ALL open/close tags in raw content (no stripping).
  // Code-fenced examples make openCount>1 → safe skip (false negative).
  const openCount = (content.match(OPEN_RE) || []).length;
  const closeCount = content.split(CLOSE_STR).length - 1;

  // Strict safety: only process when exactly 1 open + 1 close
  if (openCount !== 1 || closeCount !== 1) {
    // Phase 2 preview: open=1, close=0 could be streaming (complete=false)
    // but Phase 1 UI doesn't consume this — streaming text goes through MarkdownRenderer
    return [{ type: "text", content }];
  }

  const match = ARTIFACT_RE.exec(content);
  if (!match) {
    return [{ type: "text", content }];
  }

  // Check if the match is inside a fenced code block (``` ... ```)
  for (const fence of content.matchAll(/```[\s\S]*?```/g)) {
    if (fence.index! <= match.index && match.index + match[0].length <= fence.index! + fence[0].length) {
      return [{ type: "text", content }];
    }
  }

  const artifactContent = match[3];

  // Too large → treat as text
  if (artifactContent.length > MAX_ARTIFACT_CHARS) {
    return [{ type: "text", content }];
  }

  const rawType = match[1];
  const artifactType = KNOWN_TYPES.has(rawType) ? rawType : "code";
  const title = match[2] || "";

  const segments: MessageSegment[] = [];

  // Text before artifact
  const before = content.slice(0, match.index);
  if (before) {
    segments.push({ type: "text", content: before });
  }

  segments.push({
    type: "artifact",
    artifactType,
    title,
    content: artifactContent,
    complete: true,
  });

  // Text after artifact
  const after = content.slice(match.index + match[0].length);
  if (after) {
    segments.push({ type: "text", content: after });
  }

  return segments;
}

/**
 * Detect non-inline dependencies in HTML artifact content.
 *
 * Any resource that isn't self-contained (data:, blob:, #anchor, about:blank)
 * is treated as an external dependency that will fail in the sandboxed iframe.
 */

/** Allowlisted URL schemes that are self-contained. */
const INLINE_SCHEMES = /^(data:|blob:|about:blank|#)/i;
const URI_SCHEME = /^[a-z][a-z0-9+.-]*:/i;

/** Treat any non-inline resource URL as external, including bare relative paths. */
function isNonInlineUrl(url: string | null | undefined): boolean {
  if (!url) return false;
  const trimmed = url.trim();
  if (!trimmed) return false;
  if (INLINE_SCHEMES.test(trimmed)) return false;
  if (URI_SCHEME.test(trimmed) || /^\/\//.test(trimmed)) return true;
  // Any remaining non-empty value is a relative path/query and therefore non-inline.
  return true;
}

/** Resource attribute patterns to scan via regex (for SSR/non-DOM contexts). */
const RESOURCE_ATTR_PATTERNS = [
  // script[src], link[href]
  /<script\s[^>]*\bsrc\s*=\s*["']([^"']+)["']/gi,
  /<link\s[^>]*\bhref\s*=\s*["']([^"']+)["']/gi,
  // img[src], img[srcset]
  /<img\s[^>]*\bsrc\s*=\s*["']([^"']+)["']/gi,
  /<img\s[^>]*\bsrcset\s*=\s*["']([^"']+)["']/gi,
  // source[src], source[srcset]
  /<source\s[^>]*\bsrc\s*=\s*["']([^"']+)["']/gi,
  /<source\s[^>]*\bsrcset\s*=\s*["']([^"']+)["']/gi,
  // iframe[src], video[src], video[poster], audio[src]
  /<iframe\s[^>]*\bsrc\s*=\s*["']([^"']+)["']/gi,
  /<video\s[^>]*\bsrc\s*=\s*["']([^"']+)["']/gi,
  /<video\s[^>]*\bposter\s*=\s*["']([^"']+)["']/gi,
  /<audio\s[^>]*\bsrc\s*=\s*["']([^"']+)["']/gi,
];

/** CSS patterns: url(...) and @import */
const CSS_URL_PATTERN = /url\(\s*["']?([^"')]+)["']?\s*\)/gi;
const CSS_IMPORT_PATTERN = /@import\s+["']([^"']+)["']/gi;

/** JS network API patterns (scanned inside <script> blocks). */
const JS_NETWORK_PATTERNS = [
  /\bfetch\s*\(/,
  /\bXMLHttpRequest\b/,
  /\bnavigator\.sendBeacon\b/,
  /\bnew\s+WebSocket\b/,
  /\bnew\s+EventSource\b/,
];

/**
 * Check if an HTML string contains non-inline external dependencies.
 *
 * Returns true if ANY external resource is detected — the artifact
 * should be rendered as a code block instead of an interactive iframe.
 */
export function hasExternalResources(html: string): boolean {
  // 1. Scan resource attributes
  for (const pattern of RESOURCE_ATTR_PATTERNS) {
    pattern.lastIndex = 0;
    let match;
    while ((match = pattern.exec(html)) !== null) {
      // For srcset, check each URL entry
      const value = match[1];
      if (pattern.source.includes("srcset")) {
        const entries = value.split(",");
        for (const entry of entries) {
          const url = entry.trim().split(/\s+/)[0];
          if (isNonInlineUrl(url)) return true;
        }
      } else {
        if (isNonInlineUrl(value)) return true;
      }
    }
  }

  // 2. Scan CSS url() and @import
  for (const pattern of [CSS_URL_PATTERN, CSS_IMPORT_PATTERN]) {
    pattern.lastIndex = 0;
    let match;
    while ((match = pattern.exec(html)) !== null) {
      if (isNonInlineUrl(match[1])) return true;
    }
  }

  // 3. Scan <script> blocks for network API usage
  const scriptPattern = /<script\b[^>]*>([\s\S]*?)<\/script>/gi;
  let scriptMatch;
  while ((scriptMatch = scriptPattern.exec(html)) !== null) {
    const scriptContent = scriptMatch[1];
    for (const jsPattern of JS_NETWORK_PATTERNS) {
      if (jsPattern.test(scriptContent)) return true;
    }
  }

  return false;
}

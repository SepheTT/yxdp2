/**
 * Artifact export conversion layer.
 *
 * Keeps export logic out of ArtifactPanel.tsx so the panel only decides
 * *which* export path to use, not *how* to convert.
 */

/** Lightweight Markdown → HTML conversion for Word/PDF export.
 *  Covers: headings, tables, bold, italic, lists, horizontal rules, paragraphs.
 *  Not a full parser — just enough for structured reports. */
export function markdownToWordHtml(md: string): string {
  let html = md
    // Headings
    .replace(/^######\s+(.+)$/gm, "<h6>$1</h6>")
    .replace(/^#####\s+(.+)$/gm, "<h5>$1</h5>")
    .replace(/^####\s+(.+)$/gm, "<h4>$1</h4>")
    .replace(/^###\s+(.+)$/gm, "<h3>$1</h3>")
    .replace(/^##\s+(.+)$/gm, "<h2>$1</h2>")
    .replace(/^#\s+(.+)$/gm, "<h1>$1</h1>")
    // Bold & italic
    .replace(/\*\*(.+?)\*\*/g, "<strong>$1</strong>")
    .replace(/\*(.+?)\*/g, "<em>$1</em>")
    // Horizontal rules
    .replace(/^---+$/gm, "<hr>")
    // Unordered lists
    .replace(/^[-*]\s+(.+)$/gm, "<li>$1</li>")
    // Ordered lists
    .replace(/^\d+\.\s+(.+)$/gm, "<li>$1</li>");

  // Wrap consecutive <li> in <ul>
  html = html.replace(/((?:<li>.*<\/li>\n?)+)/g, "<ul>$1</ul>");

  // Tables: detect lines with |
  const lines = html.split("\n");
  const out: string[] = [];
  let inTable = false;
  for (const line of lines) {
    const trimmed = line.trim();
    if (trimmed.startsWith("|") && trimmed.endsWith("|")) {
      if (/^\|[\s-:|]+\|$/.test(trimmed)) continue;
      const cells = trimmed.slice(1, -1).split("|").map((c) => c.trim());
      if (!inTable) {
        out.push("<table border='1' cellpadding='4' cellspacing='0' style='border-collapse:collapse;width:100%'>");
        out.push("<tr>" + cells.map((c) => `<th>${c}</th>`).join("") + "</tr>");
        inTable = true;
      } else {
        out.push("<tr>" + cells.map((c) => `<td>${c}</td>`).join("") + "</tr>");
      }
    } else {
      if (inTable) {
        out.push("</table>");
        inTable = false;
      }
      if (trimmed && !trimmed.startsWith("<")) {
        out.push(`<p>${trimmed}</p>`);
      } else {
        out.push(line);
      }
    }
  }
  if (inTable) out.push("</table>");
  return out.join("\n");
}

// ─── Plate HTML sanitization for export ──────────────────────

/** Allowed HTML tags for export. Anything outside this list is stripped. */
const EXPORT_ALLOWED_TAGS = new Set([
  "h1", "h2", "h3", "h4", "h5", "h6",
  "p", "br", "hr",
  "ul", "ol", "li",
  "blockquote",
  "table", "thead", "tbody", "tr", "th", "td",
  "pre", "code",
  "strong", "em", "b", "i", "u", "s",
  "a", "span", "div",
]);

/** Allowed attributes per tag for export. Tags not listed get no attributes. */
const EXPORT_ALLOWED_ATTRS: Record<string, Set<string>> = {
  a: new Set(["href"]),
  td: new Set(["colspan", "rowspan"]),
  th: new Set(["colspan", "rowspan"]),
};

/** Clean Plate serializeHtml output for Word/PDF export:
 *  - Strip tags not in whitelist (keep content)
 *  - Strip ALL attributes except explicitly allowed ones
 *  - Inject export-friendly inline styles */
export function sanitizePlateHtmlForExport(rawHtml: string): string {
  // Pass 1: Strip disallowed tags and strip attributes from allowed tags
  let html = rawHtml.replace(/<(\/?)([\w-]+)([^>]*)>/g, (_match, slash, tag, attrs) => {
    const lower = tag.toLowerCase();
    if (!EXPORT_ALLOWED_TAGS.has(lower)) {
      // Not whitelisted — remove tag, keep content
      return "";
    }
    if (slash) {
      // Closing tag — no attributes needed
      return `</${lower}>`;
    }
    // Opening tag — only keep explicitly allowed attributes
    const allowedSet = EXPORT_ALLOWED_ATTRS[lower];
    let cleanAttrs = "";
    if (allowedSet) {
      const attrRegex = /\s([\w-]+)="([^"]*)"/g;
      let m: RegExpExecArray | null;
      while ((m = attrRegex.exec(attrs)) !== null) {
        if (allowedSet.has(m[1].toLowerCase())) {
          cleanAttrs += ` ${m[1]}="${m[2]}"`;
        }
      }
    }
    return `<${lower}${cleanAttrs}>`;
  });

  // Pass 2: Inject export-friendly inline styles
  html = html
    .replace(/<table>/g, '<table border="1" cellpadding="4" cellspacing="0" style="border-collapse:collapse;width:100%">')
    .replace(/<th(?=>| )/g, '<th style="background:#f0f0f0;font-weight:bold;text-align:left;padding:4px 8px"')
    .replace(/<td(?=>| )/g, '<td style="text-align:left;padding:4px 8px"')
    .replace(/<pre>/g, '<pre style="background:#f5f5f5;padding:12px;border-radius:4px;overflow-x:auto">')
    .replace(/<code>/g, '<code style="font-family:Courier New,monospace;font-size:13px">')
    .replace(/<blockquote>/g, '<blockquote style="border-left:4px solid #ddd;margin:8px 0;padding:8px 16px;color:#555">');

  return html;
}

/** Wrap body HTML in Office XML namespaces for .doc export */
export function wrapWordHtml(bodyHtml: string, title?: string): string {
  return `<html xmlns:o="urn:schemas-microsoft-com:office:office"
    xmlns:w="urn:schemas-microsoft-com:office:word"
    xmlns="http://www.w3.org/TR/REC-html40">
    <head><meta charset="utf-8">
    <style>body { font-family: 仿宋, FangSong, serif; }</style>
    </head><body>${bodyHtml}</body></html>`;
}

/** Build a print-friendly HTML document for PDF export */
export function wrapPrintHtml(bodyHtml: string, title?: string): string {
  return `<!DOCTYPE html><html><head>
    <meta charset="utf-8">
    <meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:;">
    <title>${title || "Artifact"}</title>
    <style>
      body { font-family: 仿宋, FangSong, serif; font-size: 16px; line-height: 2;
             max-width: 794px; margin: 0 auto; padding: 40px; }
      table { border-collapse: collapse; width: 100%; margin: 8px 0; }
      th, td { border: 1px solid #333; padding: 4px 8px; text-align: left; font-size: 14px; }
      th { background: #f0f0f0; }
      @media print { body { padding: 0; } }
    </style>
    </head><body>${bodyHtml}</body></html>`;
}

/** Download a Blob as a file */
export function downloadBlob(blob: Blob, filename: string): void {
  const url = URL.createObjectURL(blob);
  const a = document.createElement("a");
  a.href = url;
  a.download = filename;
  a.click();
  URL.revokeObjectURL(url);
}

/** Print HTML in a hidden iframe (for PDF export) */
export function printHtmlInIframe(htmlDoc: string): void {
  const iframe = document.createElement("iframe");
  iframe.style.position = "fixed";
  iframe.style.left = "-9999px";
  iframe.style.width = "794px";
  iframe.style.height = "1123px";
  iframe.setAttribute("sandbox", "allow-same-origin allow-modals");
  iframe.srcdoc = htmlDoc;

  iframe.onload = () => {
    const cleanup = () => {
      if (iframe.parentNode) iframe.parentNode.removeChild(iframe);
    };
    iframe.contentWindow?.addEventListener("afterprint", cleanup);
    setTimeout(cleanup, 60_000);
    iframe.contentWindow?.print();
  };

  document.body.appendChild(iframe);
}

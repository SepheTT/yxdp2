/**
 * Wrap a body fragment into a complete sandboxed HTML document.
 * Used by both inline ArtifactCard and ArtifactPanel.
 */
export function wrapHtmlArtifact(bodyFragment: string): string {
  return `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy"
  content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data: blob:;">
<script>
// Prevent iframe self-navigation (location.href, link clicks)
document.addEventListener('click', function(e) {
  var a = e.target.closest ? e.target.closest('a[href]') : null;
  if (a && a.href) { e.preventDefault(); }
});
Object.defineProperty(window, 'location', {
  set: function() { /* blocked */ },
  get: function() { return document.location; }
});
</script>
</head>
<body>${bodyFragment}</body>
</html>`;
}

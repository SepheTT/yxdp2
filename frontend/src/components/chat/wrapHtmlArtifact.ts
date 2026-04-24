/**
 * Wrap a body fragment into a complete sandboxed HTML document.
 * Used by both inline ArtifactCard and ArtifactPanel.
 *
 * Options:
 * - slidesEnabled: inject slide runtime + postMessage height sync (default: true)
 */

export interface WrapHtmlOptions {
  slidesEnabled?: boolean;
}

type ExtractedArtifactDocument = {
  headHtml: string;
  bodyHtml: string;
  rootAttrs: string;
};

const FULL_HTML_RE = /<(?:!doctype\s+html|html\b|head\b|body\b)/i;

function _normalizeRootAttrs(rawAttrs: string): string {
  if (!rawAttrs) return "";
  const kept: string[] = [];
  for (const match of rawAttrs.matchAll(/([^\s=/>]+)(?:\s*=\s*(?:"([^"]*)"|'([^']*)'|([^\s"'=<>`]+)))?/g)) {
    const name = (match[1] || "").toLowerCase();
    if (!name) continue;
    if (
      name === "class"
      || name === "style"
      || name === "lang"
      || name === "dir"
      || name === "role"
      || name.startsWith("data-")
      || name.startsWith("aria-")
    ) {
      const rawValue = match[2] ?? match[3] ?? match[4];
      kept.push(rawValue == null ? name : `${name}="${rawValue.replace(/"/g, "&quot;")}"`);
    }
  }
  return kept.join(" ");
}

function _looksLikeDeck(bodyHtml: string): boolean {
  // Accept class="deck" or id="deck" — LLMs commonly emit <div id="deck">; both are
  // semantically the same root marker here.
  const hasDeckRoot = /\b(?:class|id)\s*=\s*["'][^"']*\bdeck\b[^"']*["']/i.test(bodyHtml);
  const slideCount = (bodyHtml.match(/\bclass\s*=\s*["'][^"']*\bslide\b[^"']*["']/gi) || []).length;
  return hasDeckRoot && slideCount >= 2;
}

function _extractArtifactDocument(source: string): ExtractedArtifactDocument {
  if (!FULL_HTML_RE.test(source)) {
    const shouldEnableSlides = _looksLikeDeck(source);
    return {
      headHtml: "",
      bodyHtml: source,
      rootAttrs: shouldEnableSlides ? ' data-artifact-mode="slides"' : "",
    };
  }

  const headMatch = source.match(/<head\b[^>]*>([\s\S]*?)<\/head>/i);
  const bodyMatch = source.match(/<body\b([^>]*)>([\s\S]*?)<\/body>/i);
  const headHtml = headMatch?.[1] || "";
  const bodyHtml = bodyMatch?.[2]
    || source
      .replace(/<!doctype[^>]*>/i, "")
      .replace(/<html\b[^>]*>/i, "")
      .replace(/<\/html>/i, "")
      .replace(/<head\b[\s\S]*?<\/head>/i, "")
      .replace(/<\/?body\b[^>]*>/gi, "");

  let attrs = _normalizeRootAttrs(bodyMatch?.[1] || "");
  const alreadyMarkedSlides = /\bdata-artifact-mode\s*=\s*["']slides["']/i.test(attrs)
    || /\bdata-artifact-slides\b/i.test(attrs)
    || /\bdata-artifact-mode\s*=\s*["']slides["']/i.test(bodyHtml)
    || /\bdata-artifact-slides\b/i.test(bodyHtml);
  if (!alreadyMarkedSlides && _looksLikeDeck(bodyHtml)) {
    attrs = `${attrs}${attrs ? " " : ""}data-artifact-mode="slides"`;
  }

  return {
    headHtml,
    bodyHtml,
    rootAttrs: attrs ? ` ${attrs}` : "",
  };
}

export function wrapHtmlArtifact(
  bodyFragment: string,
  opts?: WrapHtmlOptions,
): string {
  const slidesEnabled = opts?.slidesEnabled !== false;
  const { headHtml, bodyHtml, rootAttrs } = _extractArtifactDocument(bodyFragment);
  const runtimeScript = slidesEnabled ? SLIDE_RUNTIME_SCRIPT : HEIGHT_ONLY_SCRIPT;

  return `<!DOCTYPE html>
<html>
<head>
<meta charset="utf-8">
<meta http-equiv="Content-Security-Policy"
  content="default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline'; img-src data: blob:;">
${headHtml}
<style>
html, body {
  margin: 0;
  padding: 0;
  width: 100%;
  overflow-x: hidden;
  background: transparent;
}
body {
  min-height: 100vh;
}
#artifact-fit-root {
  transform-origin: top left;
  width: max-content;
  min-width: 100%;
}
/* Slide decks declare their own 100vw/100vh layout; don't stretch the fit-root
   to max-content (which would expose horizontal deck layouts like #deck{width:10000vw})
   and don't run transform-scale on them (which would shrink everything to a thin strip). */
#artifact-fit-root[data-artifact-mode="slides"] {
  width: 100% !important;
  min-width: 0 !important;
  height: 100vh !important;
  overflow: hidden !important;
  transform: none !important;
}
#artifact-fit-root,
#artifact-fit-root * {
  box-sizing: border-box;
}
#artifact-fit-root img,
#artifact-fit-root svg,
#artifact-fit-root canvas,
#artifact-fit-root video,
#artifact-fit-root iframe,
#artifact-fit-root embed,
#artifact-fit-root object {
  max-width: 100%;
  height: auto;
}
#artifact-fit-root pre,
#artifact-fit-root code {
  white-space: pre-wrap;
  overflow-wrap: anywhere;
  word-break: break-word;
}
#artifact-fit-root table {
  width: 100% !important;
  table-layout: fixed;
}
#artifact-fit-root th,
#artifact-fit-root td {
  overflow-wrap: anywhere;
  word-break: break-word;
}
</style>
<script>
// Prevent iframe self-navigation (location.href, link clicks)
document.addEventListener('click', function(e) {
  var a = e.target.closest ? e.target.closest('a[href]') : null;
  if (a && a.href) { e.preventDefault(); }
});
try {
  var locationDesc = Object.getOwnPropertyDescriptor(window, 'location');
  if (locationDesc && locationDesc.configurable) {
    Object.defineProperty(window, 'location', {
      set: function() { /* blocked */ },
      get: function() { return document.location; }
    });
  }
} catch (err) {
  /* ignore non-configurable location */
}
</script>
</head>
<body><div id="artifact-fit-root"${rootAttrs}>${bodyHtml}</div>${runtimeScript}</body>
</html>`;
}

/**
 * Minimal height-only postMessage (no slide logic).
 * Used when slidesEnabled=false.
 */
const HEIGHT_ONLY_SCRIPT = `
<script>
(function() {
  if (window.__artifactRuntimeInit) return;
  window.__artifactRuntimeInit = true;
  var root = document.getElementById('artifact-fit-root') || document.body;
  var raf = null;

  function fitToWidth() {
    if (!root) return { height: document.body.scrollHeight, scale: 1 };
    root.style.transform = 'scale(1)';
    root.style.width = 'max-content';
    var viewportWidth = Math.max(document.documentElement.clientWidth || 0, window.innerWidth || 0, 1);
    var naturalWidth = Math.max(root.scrollWidth || 0, root.offsetWidth || 0, Math.ceil(root.getBoundingClientRect().width || 0), viewportWidth);
    var scale = naturalWidth > viewportWidth ? viewportWidth / naturalWidth : 1;
    root.style.width = naturalWidth + 'px';
    root.style.transform = 'scale(' + scale + ')';
    var scaledHeight = Math.ceil(root.getBoundingClientRect().height || document.body.scrollHeight || 0);
    document.body.style.height = scaledHeight + 'px';
    document.body.style.overflowX = 'hidden';
    return { height: scaledHeight, scale: scale };
  }

  function sendMsg(type, extra) {
    var fit = fitToWidth();
    var msg = { type: type, height: fit.height, scale: fit.scale };
    if (extra) for (var k in extra) msg[k] = extra[k];
    parent.postMessage(msg, '*');
  }

  function scheduleSend(type, extra) {
    if (raf) cancelAnimationFrame(raf);
    raf = requestAnimationFrame(function() {
      raf = null;
      sendMsg(type, extra);
    });
  }

  // Ready
  sendMsg('artifact:ready');

  // Resize observer
  if (typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(function() { scheduleSend('artifact:resize'); }).observe(document.body);
    if (root && root !== document.body) {
      new ResizeObserver(function() { scheduleSend('artifact:resize'); }).observe(root);
    }
  }
  window.addEventListener('resize', function() { scheduleSend('artifact:resize'); });
})();
</script>`;

/**
 * Full slide runtime: detection, navigation, keyboard, postMessage.
 */
const SLIDE_RUNTIME_SCRIPT = `
<script>
(function() {
  if (window.__artifactRuntimeInit) return;
  window.__artifactRuntimeInit = true;
  var root = document.getElementById('artifact-fit-root') || document.body;
  var raf = null;

  // Slide decks that declare data-artifact-mode="slides" opt out of fit-to-width scaling.
  // Reason: these layouts use horizontal-stack decks (e.g. #deck{width:10000vw}) whose
  // naturalWidth would collapse the scale factor to ~0 and shrink the whole page to a
  // tiny strip. Slides are meant to fill the iframe viewport at 100vw/100vh; let the
  // page's own CSS handle it and just report a 16:9 height for the parent iframe.
  var isSlideDeck = !!(root && root.getAttribute && root.getAttribute('data-artifact-mode') === 'slides');

  function fitToWidth() {
    if (!root) return { height: document.body.scrollHeight, scale: 1 };
    if (isSlideDeck) {
      var vw = Math.max(document.documentElement.clientWidth || 0, window.innerWidth || 0, 1);
      // Target 16:9 for a slide deck; floor at 480 so it stays usable on narrow panels.
      var h = Math.max(Math.round(vw * 9 / 16), 480);
      document.body.style.height = h + 'px';
      document.body.style.overflowX = 'hidden';
      return { height: h, scale: 1 };
    }
    root.style.transform = 'scale(1)';
    root.style.width = 'max-content';
    var viewportWidth = Math.max(document.documentElement.clientWidth || 0, window.innerWidth || 0, 1);
    var naturalWidth = Math.max(root.scrollWidth || 0, root.offsetWidth || 0, Math.ceil(root.getBoundingClientRect().width || 0), viewportWidth);
    var scale = naturalWidth > viewportWidth ? viewportWidth / naturalWidth : 1;
    root.style.width = naturalWidth + 'px';
    root.style.transform = 'scale(' + scale + ')';
    var scaledHeight = Math.ceil(root.getBoundingClientRect().height || document.body.scrollHeight || 0);
    document.body.style.height = scaledHeight + 'px';
    document.body.style.overflowX = 'hidden';
    return { height: scaledHeight, scale: scale };
  }

  function sendMsg(type, extra) {
    var fit = fitToWidth();
    var msg = { type: type, height: fit.height, scale: fit.scale };
    if (extra) for (var k in extra) msg[k] = extra[k];
    parent.postMessage(msg, '*');
  }

  function scheduleSend(type, extra) {
    if (raf) cancelAnimationFrame(raf);
    raf = requestAnimationFrame(function() {
      raf = null;
      sendMsg(type, extra);
    });
  }

  // ── Explicit slide protocol only ──
  var slides = null;
  var currentSlide = 0;

  var explicitMode = document.querySelector('[data-artifact-mode="slides"]') ||
                     document.querySelector('[data-artifact-slides]');
  if (explicitMode) {
    // Prefer slide-marked descendants within the explicit slide container.
    slides = explicitMode.querySelectorAll('section.slide, .slide');
    if (slides.length < 2) {
      slides = [];
      for (var childIdx = 0; childIdx < explicitMode.children.length; childIdx++) {
        var child = explicitMode.children[childIdx];
        if (child.tagName === 'SECTION') slides.push(child);
      }
    }
  }

  var isSlideMode = slides && slides.length >= 2;

  // Detect if the page already has its own slide navigation JS
  // (e.g. LLM generated showSlide/nextSlide functions, or uses .active class toggling)
  var hasOwnNavigation = false;
  if (isSlideMode) {
    var existingScripts = document.querySelectorAll('script');
    var currentScript = document.currentScript;
    for (var si = 0; si < existingScripts.length; si++) {
      if (currentScript && existingScripts[si] === currentScript) continue;
      var scriptText = existingScripts[si].textContent || '';
      if (/\bshowSlide\b|\bnextSlide\b|\bprevSlide\b|\bcurrentSlide\b/.test(scriptText)) {
        hasOwnNavigation = true;
        break;
      }
    }
  }

  if (isSlideMode && !hasOwnNavigation) {
    // No built-in navigation — inject ours
    // Hide all except first
    for (var i = 0; i < slides.length; i++) {
      slides[i].style.display = i === 0 ? '' : 'none';
    }

    // Create nav bar
    var nav = document.createElement('div');
    nav.style.cssText = 'position:fixed;bottom:0;left:0;right:0;background:rgba(0,0,0,0.75);color:#fff;display:flex;align-items:center;justify-content:center;gap:12px;padding:8px 16px;z-index:9999;font-family:system-ui,sans-serif;font-size:14px;';

    var prevBtn = document.createElement('button');
    prevBtn.textContent = '\\u2190 上一页';
    prevBtn.style.cssText = 'padding:4px 12px;border:1px solid rgba(255,255,255,0.3);border-radius:4px;background:transparent;color:#fff;cursor:pointer;font-size:13px;';

    var nextBtn = document.createElement('button');
    nextBtn.textContent = '下一页 \\u2192';
    nextBtn.style.cssText = prevBtn.style.cssText;

    var counter = document.createElement('span');
    counter.style.cssText = 'min-width:60px;text-align:center;';

    function updateSlide() {
      for (var j = 0; j < slides.length; j++) {
        slides[j].style.display = j === currentSlide ? '' : 'none';
        if (slides[j].classList) {
          slides[j].classList.toggle('is-active', j === currentSlide);
          slides[j].classList.toggle('is-prev', j < currentSlide);
        }
      }
      counter.textContent = (currentSlide + 1) + ' / ' + slides.length;
      prevBtn.disabled = currentSlide === 0;
      nextBtn.disabled = currentSlide === slides.length - 1;
      prevBtn.style.opacity = currentSlide === 0 ? '0.4' : '1';
      nextBtn.style.opacity = currentSlide === slides.length - 1 ? '0.4' : '1';
      sendMsg('artifact:slide-change', {
        slideIndex: currentSlide,
        slideCount: slides.length
      });
    }

    prevBtn.onclick = function() { if (currentSlide > 0) { currentSlide--; updateSlide(); } };
    nextBtn.onclick = function() { if (currentSlide < slides.length - 1) { currentSlide++; updateSlide(); } };

    nav.appendChild(prevBtn);
    nav.appendChild(counter);
    nav.appendChild(nextBtn);
    document.body.appendChild(nav);
    document.body.style.paddingBottom = '48px';

    // Keyboard navigation
    document.addEventListener('keydown', function(e) {
      if (e.key === 'ArrowLeft' && currentSlide > 0) { currentSlide--; updateSlide(); }
      if (e.key === 'ArrowRight' && currentSlide < slides.length - 1) { currentSlide++; updateSlide(); }
    });

    updateSlide();
  }

  // ── Height sync ──
  sendMsg('artifact:ready', isSlideMode ? { slideIndex: 0, slideCount: slides.length } : undefined);

  if (typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(function() { scheduleSend('artifact:resize'); }).observe(document.body);
    if (root && root !== document.body) {
      new ResizeObserver(function() { scheduleSend('artifact:resize'); }).observe(root);
    }
  }
  window.addEventListener('resize', function() { scheduleSend('artifact:resize'); });
})();
</script>`;

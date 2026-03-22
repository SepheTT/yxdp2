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

export function wrapHtmlArtifact(
  bodyFragment: string,
  opts?: WrapHtmlOptions,
): string {
  const slidesEnabled = opts?.slidesEnabled !== false;

  const runtimeScript = slidesEnabled ? SLIDE_RUNTIME_SCRIPT : HEIGHT_ONLY_SCRIPT;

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
<body>${bodyFragment}${runtimeScript}</body>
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

  function sendMsg(type, extra) {
    var msg = { type: type, height: document.body.scrollHeight };
    if (extra) for (var k in extra) msg[k] = extra[k];
    parent.postMessage(msg, '*');
  }

  // Ready
  sendMsg('artifact:ready');

  // Resize observer
  if (typeof ResizeObserver !== 'undefined') {
    new ResizeObserver(function() { sendMsg('artifact:resize'); }).observe(document.body);
  }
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

  function sendMsg(type, extra) {
    var msg = { type: type, height: document.body.scrollHeight };
    if (extra) for (var k in extra) msg[k] = extra[k];
    parent.postMessage(msg, '*');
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
    for (var si = 0; si < existingScripts.length; si++) {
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
    new ResizeObserver(function() { sendMsg('artifact:resize'); }).observe(document.body);
  }
})();
</script>`;

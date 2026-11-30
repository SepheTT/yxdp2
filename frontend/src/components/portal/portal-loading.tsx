"use client";

/**
 * /portal 专用的首屏等待动画。
 *
 * 为什么单独做一个：AuthGuard 的默认等待态（一个 Tailwind 转圈）是全站共用组件，
 * 改它会影响所有页面。这里改为在门户壳层上盖一层不透明的品牌动画，默认 spinner
 * 仍在后面、被完全遮住，其它页面行为与观感零变化。
 *
 * 动效：默认标识图（public/portal-logo.svg）轻微"呼吸" + 两圈圆角方波扩散消失
 * （用方波而不是圆圈，呼应 logo 的圆角方形）。只有图形没有文字，读屏靠 aria-label
 * 交代状态。开启"减少动态效果"时只保留静止画面。
 */

const LOADING_CSS = `
.pp-loading {
  position: fixed;
  inset: 0;
  z-index: 100;
  display: grid;
  place-items: center;
  background:
    radial-gradient(circle 40vh at 50% 38%, rgba(112,165,255,.20), transparent),
    radial-gradient(circle 30vh at 78% 76%, rgba(255,166,222,.18), transparent),
    #fbfdff;
  opacity: 1;
  transition: opacity .2s ease;
}
.pp-loading.is-out { opacity: 0; }

.pp-loading-stage { position: relative; width: 64px; height: 64px; display: grid; place-items: center; }
.pp-loading-mark {
  position: relative;
  width: 64px; height: 64px;
  animation: pp-loading-breathe 1.8s ease-in-out infinite;
  filter: drop-shadow(0 4px 10px rgba(95,100,240,.30));
}
@keyframes pp-loading-breathe {
  0%, 100% { transform: scale(1); }
  50% { transform: scale(1.07); }
}

.pp-loading-ring {
  position: absolute;
  inset: 0;
  border-radius: 17px;
  border: 2px solid rgba(127,99,245,.45);
  animation: pp-loading-ripple 2s ease-out infinite;
}
.pp-loading-ring.is-second { animation-delay: 1s; }
@keyframes pp-loading-ripple {
  0% { transform: scale(1); opacity: .5; }
  100% { transform: scale(2.1); opacity: 0; }
}

@media (prefers-reduced-motion: reduce) {
  .pp-loading-mark { animation: none; }
  .pp-loading-ring { display: none; }
}
`;

export function PortalLoading({ fadingOut = false }: { fadingOut?: boolean }) {
  return (
    <div
      className={fadingOut ? "pp-loading is-out" : "pp-loading"}
      role="status"
      aria-live="polite"
      aria-label="正在加载"
    >
      <style>{LOADING_CSS}</style>
      <div className="pp-loading-stage">
        <span className="pp-loading-ring" aria-hidden="true" />
        <span className="pp-loading-ring is-second" aria-hidden="true" />
        <img src="/portal-logo.svg" alt="" className="pp-loading-mark" />
      </div>
    </div>
  );
}

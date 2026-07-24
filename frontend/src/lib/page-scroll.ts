export type PageScrollOptions = {
  top?: number;
  left?: number;
  behavior?: ScrollBehavior;
};

const PAGE_SCROLL_CONTAINER_SELECTOR = "[data-page-scroll-container]";

export function getPageScrollContainer(): HTMLElement | null {
  if (typeof document === "undefined") return null;
  return document.querySelector<HTMLElement>(PAGE_SCROLL_CONTAINER_SELECTOR);
}

export function getPageScrollTop(): number {
  const container = getPageScrollContainer();
  if (container) return container.scrollTop;
  return typeof window === "undefined" ? 0 : window.scrollY;
}

export function scrollPageTo(options: PageScrollOptions): void {
  const container = getPageScrollContainer();
  if (container) {
    container.scrollTo(options);
    return;
  }
  if (typeof window !== "undefined") window.scrollTo(options);
}

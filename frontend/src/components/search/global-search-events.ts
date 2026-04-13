"use client";

export const OPEN_GLOBAL_SEARCH_EVENT = "app:open-global-search";

export function dispatchOpenGlobalSearch(): void {
  if (typeof window === "undefined") {
    return;
  }
  window.dispatchEvent(new Event(OPEN_GLOBAL_SEARCH_EVENT));
}

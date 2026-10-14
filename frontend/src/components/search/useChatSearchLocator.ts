"use client";

import { useEffect, useRef, type RefObject } from "react";

/** A missing/older projected message leaves the conversation usable. */
export function useChatSearchLocator(container: RefObject<HTMLElement>, messages: unknown, stopFollowing: () => void) {
  const lastLocated = useRef<HTMLElement | null>(null);
  useEffect(() => {
    let timer: ReturnType<typeof setTimeout> | undefined;
    let highlighted: HTMLElement | null = null;
    const locate = (force = false) => {
      const raw = window.location.hash.slice(1);
      if (!raw.startsWith("message-")) return;
      let id: string;
      try { id = `message-${decodeURIComponent(raw.slice(8))}`; } catch { return; }
      const element = document.getElementById(id);
      if (!element || !container.current?.contains(element) || (!force && lastLocated.current === element)) return;
      lastLocated.current = element;
      stopFollowing();
      element.scrollIntoView({ block: "center" });
      element.classList.add("ring-2", "ring-primary");
      highlighted = element;
      timer = setTimeout(() => element.classList.remove("ring-2", "ring-primary"), 2000);
    };
    const onHashChange = () => locate(true);
    locate();
    window.addEventListener("hashchange", onHashChange);
    return () => {
      window.removeEventListener("hashchange", onHashChange);
      clearTimeout(timer);
      highlighted?.classList.remove("ring-2", "ring-primary");
    };
  }, [container, messages, stopFollowing]);
}

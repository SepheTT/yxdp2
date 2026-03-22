/**
 * Shared hook for artifact iframe postMessage communication.
 *
 * Handles:
 * - message event listening with source validation
 * - height state management with clamp (200–2000px)
 * - slide state management (currentSlide / totalSlides)
 * - cleanup on unmount
 */

import { useCallback, useEffect, useRef, useState } from "react";

const MIN_HEIGHT = 200;
const MAX_HEIGHT = 2000;

function clampHeight(h: number): number {
  return Math.min(Math.max(h, MIN_HEIGHT), MAX_HEIGHT);
}

export interface ArtifactMessagingState {
  height: number | null;
  slideIndex: number | null;
  slideCount: number | null;
  isSlideMode: boolean;
}

export function useArtifactMessaging(
  iframeRef: React.RefObject<HTMLIFrameElement | null>,
  defaultHeight: number = 520,
): ArtifactMessagingState {
  const [height, setHeight] = useState<number | null>(null);
  const [slideIndex, setSlideIndex] = useState<number | null>(null);
  const [slideCount, setSlideCount] = useState<number | null>(null);
  const isSlideMode = slideCount !== null && slideCount >= 2;

  const handleMessage = useCallback(
    (event: MessageEvent) => {
      // Source validation: must come from our iframe
      if (
        !iframeRef.current ||
        event.source !== iframeRef.current.contentWindow
      ) {
        return;
      }

      const data = event.data;
      if (!data || typeof data.type !== "string") return;
      if (!data.type.startsWith("artifact:")) return;

      // Height sync
      if (typeof data.height === "number") {
        setHeight(clampHeight(data.height));
      }

      // Slide state
      if (
        data.type === "artifact:slide-change" ||
        data.type === "artifact:ready"
      ) {
        if (typeof data.slideIndex === "number") setSlideIndex(data.slideIndex);
        if (typeof data.slideCount === "number") setSlideCount(data.slideCount);
      }
    },
    [iframeRef],
  );

  useEffect(() => {
    window.addEventListener("message", handleMessage);
    return () => window.removeEventListener("message", handleMessage);
  }, [handleMessage]);

  return {
    height: height ?? defaultHeight,
    slideIndex,
    slideCount,
    isSlideMode,
  };
}

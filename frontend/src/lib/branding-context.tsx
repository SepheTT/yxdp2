"use client";

import { usePathname } from "next/navigation";
import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
  useRef,
  useState,
  type ReactNode,
} from "react";
import {
  DEFAULT_PLATFORM_BRANDING,
  getPlatformBranding,
  type PlatformBranding,
} from "@/lib/api";

// Branding is intentionally client-fetched. Do not SSR-prefetch it: server-side
// API_INTERNAL_URL may be container-only and must not leak into browser img srcs.
type BrandingContextValue = {
  branding: PlatformBranding;
  isLoaded: boolean;
  refreshBranding: () => Promise<PlatformBranding>;
};

const BrandingContext = createContext<BrandingContextValue | null>(null);

export function BrandingProvider({ children }: { children: ReactNode }) {
  const pathname = usePathname();
  const [branding, setBranding] = useState<PlatformBranding>(DEFAULT_PLATFORM_BRANDING);
  const [isLoaded, setIsLoaded] = useState(false);
  const lastBranding = useRef(DEFAULT_PLATFORM_BRANDING);

  const refreshBranding = useCallback(async () => {
    try {
      const next = await getPlatformBranding();
      lastBranding.current = next;
      setBranding(next);
      return next;
    } catch {
      return lastBranding.current;
    } finally {
      setIsLoaded(true);
    }
  }, []);

  useEffect(() => {
    void refreshBranding();
  }, [refreshBranding]);

  useEffect(() => {
    document.title = branding.app_name || DEFAULT_PLATFORM_BRANDING.app_name;
  }, [branding.app_name, pathname]);

  const value = useMemo(
    () => ({ branding, isLoaded, refreshBranding }),
    [branding, isLoaded, refreshBranding],
  );

  return <BrandingContext.Provider value={value}>{children}</BrandingContext.Provider>;
}

export function useBranding(): BrandingContextValue {
  const value = useContext(BrandingContext);
  if (value) {
    return value;
  }
  return {
    branding: DEFAULT_PLATFORM_BRANDING,
    isLoaded: true,
    refreshBranding: async () => DEFAULT_PLATFORM_BRANDING,
  };
}

"use client";

import {
  createContext,
  useCallback,
  useContext,
  useEffect,
  useMemo,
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
  refreshBranding: () => Promise<PlatformBranding>;
};

const BrandingContext = createContext<BrandingContextValue | null>(null);

export function BrandingProvider({ children }: { children: ReactNode }) {
  const [branding, setBranding] = useState<PlatformBranding>(DEFAULT_PLATFORM_BRANDING);

  const refreshBranding = useCallback(async () => {
    try {
      const next = await getPlatformBranding();
      setBranding(next);
      return next;
    } catch {
      setBranding(DEFAULT_PLATFORM_BRANDING);
      return DEFAULT_PLATFORM_BRANDING;
    }
  }, []);

  useEffect(() => {
    void refreshBranding();
  }, [refreshBranding]);

  useEffect(() => {
    if (typeof document !== "undefined") {
      document.title = branding.app_name || DEFAULT_PLATFORM_BRANDING.app_name;
    }
  }, [branding.app_name]);

  const value = useMemo(
    () => ({ branding, refreshBranding }),
    [branding, refreshBranding],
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
    refreshBranding: async () => DEFAULT_PLATFORM_BRANDING,
  };
}

"use client";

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

// Only the title is read on the server. Branding assets use the browser API base.
type BrandingContextValue = {
  branding: PlatformBranding;
  isLoaded: boolean;
  refreshBranding: (saved?: PlatformBranding) => Promise<PlatformBranding>;
};

const BrandingContext = createContext<BrandingContextValue | null>(null);

export function BrandingProvider({ children }: { children: ReactNode }) {
  const [branding, setBranding] = useState<PlatformBranding>(DEFAULT_PLATFORM_BRANDING);
  const [isLoaded, setIsLoaded] = useState(false);
  const lastBranding = useRef(DEFAULT_PLATFORM_BRANDING);
  const refreshVersion = useRef(0);

  const refreshBranding = useCallback(async (saved?: PlatformBranding) => {
    const version = ++refreshVersion.current;
    if (saved) {
      lastBranding.current = saved;
      setBranding(saved);
    }
    try {
      const next = await getPlatformBranding();
      if (version === refreshVersion.current) {
        lastBranding.current = next;
        setBranding(next);
      }
    } catch {
      // Keep the most recent confirmed branding when the read fails.
    } finally {
      if (version === refreshVersion.current) setIsLoaded(true);
    }
    return lastBranding.current;
  }, []);

  useEffect(() => {
    void refreshBranding();
  }, [refreshBranding]);

  const title = branding.app_name;
  const hasBranding = branding !== DEFAULT_PLATFORM_BRANDING;
  useEffect(() => {
    // Keep the server title until we have a confirmed browser value.
    if (!hasBranding) return;
    const syncTitle = () => {
      if (document.title !== title) document.title = title;
    };
    syncTitle();
    // Next can replace the root title after a route or query-only navigation.
    const observer = new MutationObserver(syncTitle);
    observer.observe(document.head, { childList: true, subtree: true, characterData: true });
    return () => observer.disconnect();
  }, [hasBranding, title]);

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

/**
 * 院内工作站外壳显示的名称：取主线品牌配置里的平台名称，未配置时用主线默认值。
 * 院内名称由管理员在“品牌与登录页”配置，不写死在代码里。
 */
export function workstationName(name?: string | null): string {
  return name?.trim() || DEFAULT_PLATFORM_BRANDING.app_name;
}

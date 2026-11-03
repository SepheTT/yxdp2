"use client";

import { createContext, useContext, useEffect, useState, useTransition, type ReactNode } from "react";
import { useRouter } from "next/navigation";

type NavigationOptions = { replace?: boolean; scroll?: boolean };
type ClinicalNavigation = {
  pending: boolean;
  destination: string | null;
  navigate: (href: string, options?: NavigationOptions) => void;
  prefetch: (href: string) => void;
};
const NavigationContext = createContext<ClinicalNavigation | null>(null);

export function ClinicalNavigationProvider({ children }: { children: ReactNode }) {
  const router = useRouter();
  const [pending, startTransition] = useTransition();
  const [destination, setDestination] = useState<string | null>(null);
  useEffect(() => { if (!pending) setDestination(null); }, [pending]);
  const navigate = (href: string, options: NavigationOptions = {}) => {
    setDestination(href);
    startTransition(() => {
      const routeOptions = { scroll: options.scroll ?? true };
      if (options.replace) router.replace(href, routeOptions);
      else router.push(href, routeOptions);
    });
  };
  return <NavigationContext.Provider value={{ pending, destination, navigate, prefetch: href => router.prefetch(href) }}>{children}</NavigationContext.Provider>;
}

export function useClinicalNavigation() { return useContext(NavigationContext); }

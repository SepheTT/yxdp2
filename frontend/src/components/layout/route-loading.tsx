"use client";
import { usePathname } from "next/navigation";
import { PageLoadingSkeleton, routeSkeletonVariant } from "@/components/shared/PageLoadingSkeleton";
import { useClinicalNavigation } from "./navigation-context";
export function RouteLoading() {
  const path = usePathname() || "/";
  const navigation = useClinicalNavigation();
  return <PageLoadingSkeleton variant={routeSkeletonVariant(navigation?.destination || path)} />;
}

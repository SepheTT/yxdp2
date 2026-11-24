"use client";

import { useOptionalAuth, type AuthUser } from "./auth-context";

export function canViewTechnicalDetails(
  user: Pick<AuthUser, "role"> | null | undefined,
  loading = false,
  authorized = true,
): boolean {
  return !loading && user?.role === "admin" && authorized;
}

export function useCanViewTechnicalDetails(authorized = true): boolean {
  const auth = useOptionalAuth();
  return canViewTechnicalDetails(auth?.user, auth?.loading, authorized);
}

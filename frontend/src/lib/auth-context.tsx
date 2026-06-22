"use client";

import {
  createContext,
  useContext,
  useState,
  useEffect,
  useCallback,
  useRef,
  type ReactNode,
} from "react";
import { useRouter, usePathname } from "next/navigation";
import {
  clearReviewDocumentSourceMetaCache,
  getAuthToken,
  setAuthToken,
  setUserId,
  getUserId,
  normalizeAccessProfile,
  type AccessProfile,
} from "./api";

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1"
).replace(/\/$/, "");

export interface AuthUser {
  user_id: string;
  username: string;
  display_name: string | null;
  role: string; // admin | member | viewer
  access_profile: AccessProfile;
}

interface AuthContextType {
  user: AuthUser | null;
  loading: boolean;
  login: (token: string, user: AuthUser) => void;
  logout: () => void;
  /**
   * Synchronously patch the current user with locally-known fields. Use this
   * right after a PATCH /auth/me succeeds, so header/sidebar reflect the new
   * display_name immediately without waiting on a /auth/me round-trip.
   *
   * Caller MUST supply the new display_name value (string or null).
   * IMPORTANT: caller MUST pass `expectedUserId` (the user_id from the PATCH
   * /auth/me response). The patch is dropped if context.user is null or its
   * user_id no longer matches. This protects against a slow PATCH: if the
   * user logs out and switches to account B before A's PATCH returns, the
   * late-arriving patch will be discarded instead of being applied to B.
   */
  updateUserProfile: (
    expectedUserId: string,
    patch: Pick<AuthUser, "display_name">,
  ) => void;
  /**
   * Best-effort: re-fetch /auth/me and update context. Used as a
   * calibration after updateUserProfile. Silently no-ops on failure
   * (keeps existing user; the next natural refresh will retry).
   */
  refreshMe: () => Promise<void>;
}

const AuthContext = createContext<AuthContextType | null>(null);

export function useAuth(): AuthContextType {
  const ctx = useContext(AuthContext);
  if (!ctx) throw new Error("useAuth must be used within AuthProvider");
  return ctx;
}

/**
 * Check if any explicit credential exists that could authenticate against the backend.
 * Returns false when nothing has been stored, so the guard redirects to /login
 * on a fresh browser in production mode.
 */
function hasAnyCredential(): boolean {
  if (typeof window === "undefined") return false;
  if (getAuthToken()) return true;
  // A non-default user_id means someone has logged in before or explicitly set identity
  const uid = getUserId();
  if (uid && uid !== "default") return true;
  return false;
}

function normalizeAuthUser(data: Partial<AuthUser> & {
  user_id: string;
  username: string;
  role: string;
}): AuthUser {
  return {
    user_id: data.user_id,
    username: data.username,
    display_name: data.display_name ?? null,
    role: data.role,
    access_profile: normalizeAccessProfile(data.access_profile),
  };
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);
  const router = useRouter();
  // Identity epoch — incremented on every login/logout so that in-flight
  // /auth/me responses fired against a now-stale credential can be discarded
  // before they overwrite the current user. Prevents a "ghost user" coming
  // back after logout, and prevents account-A's response from overwriting
  // account-B's state after a quick re-login.
  const authEpochRef = useRef(0);

  useEffect(() => {
    const token = getAuthToken();
    if (!token) {
      // No JWT — try debug/legacy path via X-User-Id
      const headers: Record<string, string> = {};
      const uid = getUserId();
      if (uid) headers["X-User-Id"] = uid;

      fetch(`${API_BASE}/auth/me`, { headers })
        .then((r) => (r.ok ? r.json() : Promise.reject()))
        .then((json) => {
          const data = json?.data ?? json;
          if (!data?.user_id || !data?.username || !data?.role) {
            throw new Error("invalid auth payload");
          }
          setUser(normalizeAuthUser(data));
          if (data?.user_id) setUserId(data.user_id);
        })
        .catch(() => {
          // Debug/legacy probe failed — clear stale user_id to prevent
          // hasAnyCredential() from keeping user on broken pages
          clearReviewDocumentSourceMetaCache();
          setUserId("");
        })
        .finally(() => setLoading(false));
      return;
    }
    // JWT path
    fetch(`${API_BASE}/auth/me`, {
      headers: { Authorization: `Bearer ${token}` },
    })
      .then((r) => (r.ok ? r.json() : Promise.reject()))
      .then((json) => {
        const data = json?.data ?? json;
        if (!data?.user_id || !data?.username || !data?.role) {
          throw new Error("invalid auth payload");
        }
        setUser(normalizeAuthUser(data));
        if (data?.user_id) setUserId(data.user_id);
      })
      .catch(() => {
        // JWT expired or invalid — clear all stored credentials
        clearReviewDocumentSourceMetaCache();
        setAuthToken("");
        setUserId("");
      })
      .finally(() => setLoading(false));
  }, []);

  const login = useCallback((token: string, u: AuthUser) => {
    authEpochRef.current += 1;
    clearReviewDocumentSourceMetaCache();
    setAuthToken(token);
    setUserId(u.user_id);
    setUser(normalizeAuthUser(u));
  }, []);

  const logout = useCallback(() => {
    authEpochRef.current += 1;
    clearReviewDocumentSourceMetaCache();
    setAuthToken("");
    setUserId("");
    setUser(null);
    router.replace("/login");
  }, [router]);

  const updateUserProfile = useCallback(
    (expectedUserId: string, patch: Pick<AuthUser, "display_name">) => {
      // Drop the patch if user has logged out (prev null) or switched to a
      // different account (prev.user_id !== expectedUserId). This catches the
      // race where a slow PATCH /auth/me returns long after the user has
      // moved on — without this guard, the late patch would land on the new
      // account and corrupt its displayed name.
      setUser((prev) =>
        prev && prev.user_id === expectedUserId ? { ...prev, ...patch } : prev,
      );
    },
    [],
  );

  const refreshMe = useCallback(async () => {
    // Snapshot the current identity epoch. If login/logout happens while
    // /auth/me is in flight, this guard discards the stale response instead
    // of clobbering the new user (or resurrecting the logged-out user).
    const startedAtEpoch = authEpochRef.current;
    const token = getAuthToken();
    const headers: Record<string, string> = {};
    if (token) {
      headers["Authorization"] = `Bearer ${token}`;
    } else {
      const uid = getUserId();
      if (uid) headers["X-User-Id"] = uid;
    }
    try {
      const res = await fetch(`${API_BASE}/auth/me`, { headers });
      if (!res.ok) return;
      // Fast-path bail: if identity already rotated by the time headers
      // landed, skip the JSON parse entirely.
      if (authEpochRef.current !== startedAtEpoch) return;
      const json = await res.json();
      const data = json?.data ?? json;
      if (!data?.user_id || !data?.username || !data?.role) return;
      // CRITICAL: re-check inside the setUser updater. The window between
      // `await res.json()` resolving and this updater running can span an
      // entire logout+login cycle, so checks made before `await res.json()`
      // are insufficient. We re-verify epoch AND user_id against the
      // current React state to ensure we are still writing for the same
      // identity that started the request.
      setUser((prev) => {
        if (authEpochRef.current !== startedAtEpoch) return prev; // logged out / switched
        if (!prev) return prev;                                    // logged out (null)
        if (prev.user_id !== data.user_id) return prev;            // switched to another account
        return normalizeAuthUser(data);
      });
    } catch {
      // Silently keep the current user; the next natural refresh will retry.
    }
  }, []);

  return (
    <AuthContext.Provider value={{ user, loading, login, logout, updateUserProfile, refreshMe }}>
      {children}
    </AuthContext.Provider>
  );
}

// Admin-only route prefixes — viewers/members are redirected to "/"
const ADMIN_ROUTES = [
  "/users", "/departments", "/skills", "/skill-assets", "/sandbox", "/releases",
  "/admin-market", "/admin-settings", "/audits", "/nanobot-config",
  "/external-apis", "/external-tenants", "/platform-config", "/skill-packages", "/skill-platform",
  "/skill-studio", "/sandbox-settings",
];

// Member+ routes — viewers are redirected, but members can access
// /kb-submissions: submitter sees own submissions, dept head sees dept pending
const MEMBER_ROUTES = [
  "/kb-submissions",
];

function isPublicSkillRunRoute(pathname: string): boolean {
  return /^\/skills\/[^/]+\/run(?:\/|$)/.test(pathname);
}

function isSkillStudioMemberRoute(pathname: string): boolean {
  return pathname === "/skill-studio/ai-create"
    || pathname.startsWith("/skill-studio/ai-create/");
}

export function isAdminRoute(pathname: string): boolean {
  if (isPublicSkillRunRoute(pathname)) {
    return false;
  }
  if (isSkillStudioMemberRoute(pathname)) {
    return false;
  }
  // /kb is admin-only, but /kb-submissions is member+ (must check before /kb prefix)
  if (MEMBER_ROUTES.some((prefix) => pathname.startsWith(prefix))) {
    return false;
  }
  return ADMIN_ROUTES.some((prefix) => pathname.startsWith(prefix))
    || pathname.startsWith("/kb"); // /kb (admin KB management) is admin-only
}

export function isMemberRoute(pathname: string): boolean {
  return isSkillStudioMemberRoute(pathname)
    || MEMBER_ROUTES.some((prefix) => pathname.startsWith(prefix));
}

const ROLE_LEVEL: Record<string, number> = { viewer: 0, member: 1, admin: 2 };

export function AuthGuard({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const adminRoute = isAdminRoute(pathname);
  const memberRoute = isMemberRoute(pathname);
  const chatFirstOffChat =
    user?.access_profile === "chat_first" && !pathname.startsWith("/chat");

  useEffect(() => {
    if (loading) return;
    if (!user && !hasAnyCredential()) {
      router.replace("/login");
      return;
    }
    // chat_first users are locked to /chat; any other route bounces back.
    if (chatFirstOffChat) {
      router.replace("/chat");
      return;
    }
    // Role-based route guard: non-admin can't access admin pages
    if (adminRoute && (!user || user.role !== "admin")) {
      router.replace(user ? "/" : "/login");
    }
    // Member+ route guard: viewer can't access member pages
    if (memberRoute && (!user || (ROLE_LEVEL[user.role] ?? 0) < 1)) {
      router.replace(user ? "/" : "/login");
    }
  }, [adminRoute, memberRoute, chatFirstOffChat, loading, pathname, router, user]);

  if (loading) {
    return (
      <div className="flex h-screen items-center justify-center">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary" />
      </div>
    );
  }

  if (adminRoute && (!user || user.role !== "admin")) {
    return (
      <div className="flex h-screen items-center justify-center">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary" />
      </div>
    );
  }

  if (memberRoute && (!user || (ROLE_LEVEL[user.role] ?? 0) < 1)) {
    return (
      <div className="flex h-screen items-center justify-center">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary" />
      </div>
    );
  }

  // chat_first users momentarily off /chat: show loader while the redirect
  // above reroutes them. Prevents flashing the workbench UI.
  if (chatFirstOffChat) {
    return (
      <div className="flex h-screen items-center justify-center">
        <div className="animate-spin rounded-full h-8 w-8 border-b-2 border-primary" />
      </div>
    );
  }

  // Allow through if user hydrated OR any credential exists (debug/admin-token/etc)
  if (!user && !hasAnyCredential()) return null;
  return <>{children}</>;
}

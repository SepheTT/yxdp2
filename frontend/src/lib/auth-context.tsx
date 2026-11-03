"use client";

import { PageLoadingSkeleton, routeSkeletonVariant } from "@/components/shared/PageLoadingSkeleton";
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
  getFeatureFlagsResult,
  getAuthToken,
  resolveLogoutUrl,
  setAuthToken,
  setUserId,
  getUserId,
  normalizeAccessProfile,
  type AccessProfile,
} from "./api";
import {
  canAccessProductCapability,
  matchProductCapability,
  type ProductRole,
} from "./product-capabilities";

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1"
).replace(/\/$/, "");

export interface AuthUser {
  user_id: string;
  username: string;
  display_name: string | null;
  role: string; // admin | member | viewer
  access_profile: AccessProfile;
  department: string | null;
  is_department_head: boolean;
  is_clinical_reviewer: boolean;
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
    department: data.department ?? null,
    is_department_head: Boolean(data.is_department_head),
    is_clinical_reviewer: Boolean(data.is_clinical_reviewer),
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
    // 先取出当前 token：登出地址要带 id_token_hint，必须用**还没清掉**的凭据去换。
    const outgoingToken = getAuthToken();
    clearReviewDocumentSourceMetaCache();
    setAuthToken("");
    setUserId("");
    setUser(null);
    // LOCAL（非上游）：统一登录开着时，本系统登出必须同时结束 SSO 会话，
    // 否则会出现"登出了又自动登回来"。关闭时行为与改动前逐字一致。
    void resolveLogoutUrl(outgoingToken)
      .then((target) => {
        if (target === "/login") {
          router.replace("/login");
          return;
        }
        window.location.replace(target);
      })
      .catch(() => router.replace("/login"));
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

export function isAdminRoute(pathname: string): boolean {
  const capability = matchProductCapability(pathname);
  return Boolean(capability && capability.audience.length === 1 && capability.audience[0] === "admin");
}

export function isMemberRoute(pathname: string): boolean {
  const capability = matchProductCapability(pathname);
  return Boolean(
    capability
      && capability.audience.includes("member")
      && !capability.audience.includes("viewer"),
  );
}

/** Matches cancel/continue/retry: member role plus owner, or administrator. */
export function canExecuteOwnedRun(user: AuthUser | null, ownerUserId?: string | null): boolean {
  return !!user && (user.role === "admin" || (user.role === "member" && !!ownerUserId && ownerUserId === user.user_id));
}

export function AuthGuard({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  const router = useRouter();
  const pathname = usePathname();
  const [featureFlags, setFeatureFlags] = useState<Record<string, boolean> | null>(null);
  useEffect(() => {
    let active = true;
    void getFeatureFlagsResult().then(result => {
      if (active) setFeatureFlags(Object.fromEntries(Object.entries(result.flags).filter((entry): entry is [string, boolean] => typeof entry[1] === "boolean")));
    }).catch(() => { if (active) setFeatureFlags({}); });
    return () => { active = false; };
  }, []);
  const routeCapability = matchProductCapability(pathname);
  const patientRecordsDenied = pathname === "/patient-records" || pathname.startsWith("/patient-records/");
  const routeAllowed = !routeCapability || !user || canAccessProductCapability(routeCapability, {
    role: user.role as ProductRole,
    accessProfile: user.access_profile,
    isDepartmentHead: user.is_department_head,
    isClinicalReviewer: user.is_clinical_reviewer,
    featureFlags: featureFlags ?? {},
  });
  const chatFirstOffChat =
    user?.access_profile === "chat_first" && !pathname.startsWith("/chat");
  /**
   * 等待态改用**骨架屏**（上游临床设计）：与页面结构一致，先占位再换真实内容。
   * 下面的跳转等待与权限等待同源，都用同一个骨架组件。
   */

  useEffect(() => {
    if (loading) return;
    if (!user && !hasAnyCredential()) {
      router.replace("/login");
      return;
    }
  }, [loading, router, user]);

  if (loading) return <PageLoadingSkeleton variant={routeSkeletonVariant(pathname)} label="正在验证登录状态" />;

  if (patientRecordsDenied && user?.access_profile === "chat_first") {
    return <main className="mx-auto max-w-xl p-8"><h1 className="text-xl font-semibold">无权访问病历</h1><p className="mt-2 text-muted-foreground">当前账号不能使用病历中心。</p></main>;
  }

  if (user && (!routeAllowed || chatFirstOffChat)) {
    const context = { role: user.role as ProductRole, accessProfile: user.access_profile,
      isDepartmentHead: user.is_department_head, isClinicalReviewer: user.is_clinical_reviewer };
    const permissionDenied = chatFirstOffChat || (routeCapability && !canAccessProductCapability(routeCapability, context));
    const waiting = !permissionDenied && featureFlags === null;
    const returnRoute = user.access_profile === "chat_first" ? "/chat" : "/";
    const returnCapability = matchProductCapability(returnRoute);
    const canReturn = !!returnCapability && canAccessProductCapability(returnCapability, { ...context, featureFlags: featureFlags ?? {} });
    if (waiting) return <PageLoadingSkeleton variant={routeSkeletonVariant(pathname)} label="正在确认功能状态" />;
    return <main className="mx-auto max-w-xl p-8" aria-live="polite">
      <h1 className="text-xl font-semibold">{permissionDenied ? "无权访问" : waiting ? "正在确认功能是否开启" : "功能未开启"}</h1>
      <p className="mt-2 text-muted-foreground">{permissionDenied ? "当前账号不能使用此页面，请返回可用入口。" : waiting ? "请稍候，正在读取功能状态。" : "此功能暂未开启或状态读取失败，请稍后刷新重试。"}</p>
      {canReturn ? <a className="mt-4 inline-block underline" href={returnRoute}>{returnRoute === "/chat" ? "返回任务" : "返回首页"}</a> : <button className="mt-4 underline" onClick={() => router.replace("/login")}>返回登录</button>}
    </main>;
  }

  // Allow through if user hydrated OR any credential exists (debug/admin-token/etc)
  if (!user && !hasAnyCredential()) return null;
  return <>{children}</>;
}

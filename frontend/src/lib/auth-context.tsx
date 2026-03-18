"use client";

import {
  createContext,
  useContext,
  useState,
  useEffect,
  useCallback,
  type ReactNode,
} from "react";
import { useRouter } from "next/navigation";
import { getAuthToken, setAuthToken, setUserId, getUserId } from "./api";

const API_BASE = (
  process.env.NEXT_PUBLIC_API_BASE_URL ?? "http://127.0.0.1:8000/api/v1"
).replace(/\/$/, "");

export interface AuthUser {
  user_id: string;
  username: string;
  display_name: string | null;
  role: string; // admin | member | viewer
}

interface AuthContextType {
  user: AuthUser | null;
  loading: boolean;
  login: (token: string, user: AuthUser) => void;
  logout: () => void;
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
  if (localStorage.getItem("admin_token")) return true;
  // A non-default user_id means someone has logged in before or explicitly set identity
  const uid = getUserId();
  if (uid && uid !== "default") return true;
  return false;
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const [user, setUser] = useState<AuthUser | null>(null);
  const [loading, setLoading] = useState(true);
  const router = useRouter();

  useEffect(() => {
    const token = getAuthToken();
    if (!token) {
      // No JWT — try debug/legacy path via X-User-Id + admin_token
      const headers: Record<string, string> = {};
      const uid = getUserId();
      if (uid) headers["X-User-Id"] = uid;
      const adminToken = typeof window !== "undefined"
        ? localStorage.getItem("admin_token")
        : null;
      if (adminToken) headers["X-Admin-Token"] = adminToken;

      fetch(`${API_BASE}/auth/me`, { headers })
        .then((r) => (r.ok ? r.json() : Promise.reject()))
        .then((json) => {
          const data = json?.data ?? json;
          setUser(data);
          if (data?.user_id) setUserId(data.user_id);
        })
        .catch(() => {
          // Debug/legacy probe failed — no user, guard will decide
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
        setUser(data);
        if (data?.user_id) setUserId(data.user_id);
      })
      .catch(() => {
        // JWT expired or invalid — clear all stored credentials
        setAuthToken("");
        setUserId("");
      })
      .finally(() => setLoading(false));
  }, []);

  const login = useCallback((token: string, u: AuthUser) => {
    setAuthToken(token);
    setUserId(u.user_id);
    // NOTE: Do NOT clear admin_token here — admin routes still use X-Admin-Token
    // in PR1. PR2 will migrate admin routes to require_role("admin") and then
    // admin_token can be cleared on login/logout.
    setUser(u);
  }, []);

  const logout = useCallback(() => {
    setAuthToken("");
    setUserId("");
    if (typeof window !== "undefined") {
      localStorage.removeItem("admin_token");
    }
    setUser(null);
    router.replace("/login");
  }, [router]);

  return (
    <AuthContext.Provider value={{ user, loading, login, logout }}>
      {children}
    </AuthContext.Provider>
  );
}

export function AuthGuard({ children }: { children: ReactNode }) {
  const { user, loading } = useAuth();
  const router = useRouter();

  useEffect(() => {
    if (!loading && !user && !hasAnyCredential()) {
      router.replace("/login");
    }
  }, [loading, user, router]);

  if (loading) {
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

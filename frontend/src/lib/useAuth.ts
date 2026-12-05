"use client";

import { createContext, createElement, useCallback, useContext, useEffect, useMemo, useState } from "react";
import {
  bootstrapAuth,
  getAuthMe,
  getAuthStatus,
  loginAuth,
  logoutAuth,
  type AuthUser,
} from "@/lib/api";

const TOKEN_KEY = "aims2_auth_token";

const DISABLED_USER: User = {
  id: "local",
  username: "Local User",
  email: "",
  createdAt: new Date().toISOString(),
};

export interface User {
  id: string;
  username: string;
  email: string;
  createdAt: string;
  role?: string;
}

interface AuthResult {
  success: boolean;
  error?: string;
}

interface AuthContextValue {
  user: User | null;
  loading: boolean;
  authEnabled: boolean;
  bootstrapRequired: boolean;
  signUp: (username: string, email: string, password: string) => Promise<AuthResult>;
  signIn: (identifier: string, password: string) => Promise<AuthResult>;
  signOut: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);

function toUser(user: AuthUser): User {
  return {
    id: user.id,
    username: user.username,
    email: user.email || "",
    createdAt: user.created_at,
    role: user.role,
  };
}

function installAuthFetchInterceptor() {
  if (typeof window === "undefined") return () => {};
  const current = window.fetch as typeof window.fetch & { __aims2AuthWrapped?: boolean };
  if (current.__aims2AuthWrapped) return () => {};
  const original = current.bind(window);
  const wrapped = ((input: RequestInfo | URL, init?: RequestInit) => {
    const url = typeof input === "string" ? input : input instanceof URL ? input.toString() : input.url;
    const token = window.localStorage.getItem(TOKEN_KEY);
    if (token && (url.startsWith("/api") || url.startsWith("/assets"))) {
      const headers = new Headers(input instanceof Request ? input.headers : undefined);
      new Headers(init?.headers).forEach((value, key) => headers.set(key, value));
      if (!headers.has("Authorization")) headers.set("Authorization", `Bearer ${token}`);
      return original(input, { ...init, headers });
    }
    return original(input, init);
  }) as typeof window.fetch & { __aims2AuthWrapped?: boolean };
  wrapped.__aims2AuthWrapped = true;
  window.fetch = wrapped;
  return () => {
    if (window.fetch === wrapped) window.fetch = original;
  };
}

export function AuthProvider({ children }: { children: React.ReactNode }) {
  const [user, setUser] = useState<User | null>(null);
  const [loading, setLoading] = useState(true);
  const [authEnabled, setAuthEnabled] = useState(false);
  const [bootstrapRequired, setBootstrapRequired] = useState(false);

  useEffect(() => installAuthFetchInterceptor(), []);

  useEffect(() => {
    let active = true;
    (async () => {
      try {
        const status = await getAuthStatus();
        if (!active) return;
        setAuthEnabled(status.enabled);
        setBootstrapRequired(status.bootstrap_required);
        if (!status.enabled) {
          setUser(DISABLED_USER);
          return;
        }
        if (status.bootstrap_required) {
          setUser(null);
          return;
        }
        try {
          const session = await getAuthMe();
          if (active) setUser(toUser(session.user));
        } catch {
          if (active) {
            window.localStorage.removeItem(TOKEN_KEY);
            setUser(null);
          }
        }
      } catch {
        // A local backend without auth remains usable if the status endpoint
        // is temporarily unavailable during frontend startup.
        if (active) {
          setAuthEnabled(false);
          setUser(DISABLED_USER);
        }
      } finally {
        if (active) setLoading(false);
      }
    })();
    return () => {
      active = false;
    };
  }, []);

  const signUp = useCallback(async (username: string, email: string, password: string): Promise<AuthResult> => {
    if (!authEnabled) return { success: true };
    try {
      const session = await bootstrapAuth(username, password, email);
      window.localStorage.setItem(TOKEN_KEY, session.token);
      setUser(toUser(session.user));
      setBootstrapRequired(false);
      return { success: true };
    } catch (error) {
      return { success: false, error: error instanceof Error ? error.message : "Sign up failed" };
    }
  }, [authEnabled]);

  const signIn = useCallback(async (identifier: string, password: string): Promise<AuthResult> => {
    if (!authEnabled) return { success: true };
    try {
      const session = await loginAuth(identifier, password);
      window.localStorage.setItem(TOKEN_KEY, session.token);
      setUser(toUser(session.user));
      return { success: true };
    } catch (error) {
      return { success: false, error: error instanceof Error ? error.message : "Sign in failed" };
    }
  }, [authEnabled]);

  const signOut = useCallback(async () => {
    window.localStorage.removeItem(TOKEN_KEY);
    if (authEnabled) {
      try {
        await logoutAuth();
      } catch {
        // The local session is already removed; a stopped backend should not
        // prevent the user from leaving the browser session.
      }
      setUser(null);
    } else {
      setUser(DISABLED_USER);
    }
  }, [authEnabled]);

  const value = useMemo(() => ({
    user,
    loading,
    authEnabled,
    bootstrapRequired,
    signUp,
    signIn,
    signOut,
  }), [user, loading, authEnabled, bootstrapRequired, signUp, signIn, signOut]);

  return createElement(AuthContext.Provider, { value }, children);
}

export function useAuth(): AuthContextValue {
  const context = useContext(AuthContext);
  if (!context) throw new Error("useAuth must be used inside AuthProvider");
  return context;
}

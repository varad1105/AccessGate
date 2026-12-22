import { createContext, useContext, useEffect, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { apiRequest, ApiError } from "../lib/api";
import { notifyToast } from "../components/feedback";

export type Role = "consumer" | "owner" | "auditor";

export interface User {
  id: string;
  username: string;
  role: Role;
  display_name: string;
}

interface AuthContextValue {
  user: User | null;
  loading: boolean;
  login: (username: string, password: string) => Promise<User>;
  logout: () => Promise<void>;
}

const AuthContext = createContext<AuthContextValue | null>(null);
const AUTH_SYNC_KEY = "accessgate:auth-sync";

function notifyOtherTabs(type: "login" | "logout") {
  try {
    localStorage.setItem(AUTH_SYNC_KEY, JSON.stringify({ type, at: Date.now() }));
  } catch {
    // localStorage can be unavailable in privacy modes; session still refreshes on focus.
  }
}

async function fetchSession(): Promise<User | null> {
  try {
    return await apiRequest<User>("/api/auth/me");
  } catch (error) {
    if (error instanceof ApiError && error.status === 401 && error.code === "UNAUTHENTICATED") {
      return null;
    }
    throw error;
  }
}

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const sessionQuery = useQuery({
    queryKey: ["session"],
    queryFn: fetchSession,
    retry: false,
    staleTime: 0,
    refetchOnWindowFocus: true,
    refetchOnReconnect: true,
  });

  useEffect(() => {
    async function refreshSession(onlyIfChanged: boolean) {
      const previous = queryClient.getQueryData<User | null>(["session"]);
      try {
        const fresh = await queryClient.fetchQuery({
          queryKey: ["session"],
          queryFn: fetchSession,
          staleTime: 0,
          retry: false,
        });
        const changed = (previous?.id ?? null) !== (fresh?.id ?? null);
        if (changed) {
          // Never show the previous account's cached requests or inbox to a new user.
          queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== "session" });
        }
        queryClient.setQueryData(["session"], fresh);
        if (onlyIfChanged && changed) {
          notifyToast(
            fresh
              ? `Session changed in another tab. You are now signed in as ${fresh.display_name}.`
              : "You were signed out in another tab.",
            "error",
          );
        }
      } catch {
        // Keep the existing cached session if /me cannot be refreshed right now.
      }
    }

    function handleStorage(event: StorageEvent) {
      if (event.key !== AUTH_SYNC_KEY) return;
      let type = "";
      try {
        type = (JSON.parse(event.newValue ?? "{}") as { type?: string }).type ?? "";
      } catch {
        type = "";
      }
      if (type === "logout") {
        queryClient.setQueryData(["session"], null);
        void queryClient.removeQueries({
          predicate: (query) => query.queryKey[0] !== "session",
        });
      }
      void refreshSession(true);
    }

    function handleForbidden() {
      // A 403 can mean another tab replaced the shared auth cookie. Re-check identity.
      void refreshSession(true);
    }

    function handleVisibility() {
      if (document.visibilityState === "visible") void refreshSession(false);
    }

    window.addEventListener("storage", handleStorage);
    window.addEventListener("accessgate:forbidden", handleForbidden);
    document.addEventListener("visibilitychange", handleVisibility);
    return () => {
      window.removeEventListener("storage", handleStorage);
      window.removeEventListener("accessgate:forbidden", handleForbidden);
      document.removeEventListener("visibilitychange", handleVisibility);
    };
  }, [queryClient]);

  async function login(username: string, password: string): Promise<User> {
    const user = await apiRequest<User>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
    const previous = queryClient.getQueryData<User | null>(["session"]);
    if ((previous?.id ?? null) !== user.id) {
      queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== "session" });
    }
    queryClient.setQueryData(["session"], user);
    notifyOtherTabs("login");
    return user;
  }

  async function logout(): Promise<void> {
    await apiRequest("/api/auth/logout", { method: "POST" });
    queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== "session" });
    queryClient.setQueryData(["session"], null);
    notifyOtherTabs("logout");
  }

  return (
    <AuthContext.Provider value={{
      user: sessionQuery.data ?? null,
      loading: sessionQuery.isPending,
      login,
      logout,
    }}>
      {children}
    </AuthContext.Provider>
  );
}

export function useAuth(): AuthContextValue {
  const value = useContext(AuthContext);
  if (!value) throw new Error("useAuth must be used inside AuthProvider");
  return value;
}

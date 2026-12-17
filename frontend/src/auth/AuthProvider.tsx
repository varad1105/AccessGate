import { createContext, useContext, type ReactNode } from "react";
import { useQuery, useQueryClient } from "@tanstack/react-query";

import { apiRequest, ApiError } from "../lib/api";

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

export function AuthProvider({ children }: { children: ReactNode }) {
  const queryClient = useQueryClient();
  const sessionQuery = useQuery({
    queryKey: ["session"],
    queryFn: async () => {
      try {
        return await apiRequest<User>("/api/auth/me");
      } catch (error) {
        if (error instanceof ApiError && error.status === 401 && error.code === "UNAUTHENTICATED") {
          return null;
        }
        throw error;
      }
    },
    retry: false,
  });

  async function login(username: string, password: string): Promise<User> {
    const user = await apiRequest<User>("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ username, password }),
    });
    queryClient.setQueryData(["session"], user);
    return user;
  }

  async function logout(): Promise<void> {
    await apiRequest("/api/auth/logout", { method: "POST" });
    queryClient.removeQueries({ predicate: (query) => query.queryKey[0] !== "session" });
    queryClient.setQueryData(["session"], null);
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
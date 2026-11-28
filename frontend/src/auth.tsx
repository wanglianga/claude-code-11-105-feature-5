import { createContext, useContext, useEffect, useState, type ReactNode } from "react";
import { api, setToken } from "./api";
import type { Person } from "./types";

interface AuthState {
  person: Person | null;
  login: (code: string, password: string) => Promise<void>;
  logout: () => void;
}

const AuthContext = createContext<AuthState>({
  person: null,
  login: async () => {},
  logout: () => {},
});

export function AuthProvider({ children }: { children: ReactNode }) {
  const [person, setPerson] = useState<Person | null>(null);

  useEffect(() => {
    api
      .me()
      .then(setPerson)
      .catch(() => setToken(null));
  }, []);

  const login = async (code: string, password: string) => {
    const out = await api.login(code, password);
    setToken(out.token);
    setPerson(out.person);
  };

  const logout = () => {
    setToken(null);
    setPerson(null);
  };

  return <AuthContext.Provider value={{ person, login, logout }}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  return useContext(AuthContext);
}

import { createContext, useCallback, useContext, useEffect, useState } from "react";
import {
  api,
  clearTokens,
  hasStoredSession,
  refreshSession,
  setAuthLostHandler,
  storeTokens,
} from "./api.js";

const RANK = { staff: 1, admin: 2, owner: 3 };
const AuthContext = createContext(null);

export function AuthProvider({ children }) {
  const [session, setSession] = useState(null); // { user, tenant }
  const [status, setStatus] = useState(hasStoredSession() ? "loading" : "out");

  const adopt = (data) => {
    setSession({ user: data.user, tenant: data.tenant });
    setStatus("in");
  };
  const logout = useCallback(() => {
    clearTokens();
    setSession(null);
    setStatus("out");
  }, []);

  useEffect(() => {
    setAuthLostHandler(logout);
  }, [logout]);

  useEffect(() => {
    if (status === "loading") {
      refreshSession().then(adopt).catch(logout);
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const login = async (email, password) => {
    const data = await api("/api/v1/auth/login", {
      method: "POST",
      body: { email, password },
      auth: false,
    });
    storeTokens(data);
    adopt(data);
  };

  const changePassword = async (current_password, new_password) => {
    const data = await api("/api/v1/auth/change-password", {
      method: "POST",
      body: { current_password, new_password },
    });
    storeTokens(data); // other sessions are signed out; this one gets fresh tokens
    adopt(data);
  };

  const can = (minimum) => (RANK[session?.user.role] ?? 0) >= RANK[minimum];

  return (
    <AuthContext.Provider value={{ ...session, status, login, logout, changePassword, can }}>
      {children}
    </AuthContext.Provider>
  );
}

export const useAuth = () => useContext(AuthContext);

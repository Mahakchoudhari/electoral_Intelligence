import { useCallback, useEffect, useState } from "react";
import {
  fetchRegularUserMe,
  fetchRootAdminMe,
  loginRegularUser as apiLoginRegularUser,
  loginRootAdmin as apiLoginRootAdmin,
  logoutRegularUser as apiLogoutRegularUser,
  logoutRootAdmin as apiLogoutRootAdmin,
} from "../../modules/analytics/services/analyticsApi.js";
import { AuthContext } from "./authContextStore.js";
import {
  clearRegularUserToken,
  clearRootAdminToken,
  purgeLegacySessionKeys,
  readRegularUserToken,
  readRootAdminToken,
  saveRegularUserToken,
  saveRootAdminToken,
} from "./sessionKeys.js";

export function AuthProvider({ children }) {
  const [regularSession, setRegularSession] = useState(null);
  const [rootAdminSession, setRootAdminSession] = useState(null);
  const [hydrating, setHydrating] = useState(true);

  useEffect(() => {
    let active = true;
    purgeLegacySessionKeys();
    const storedUserToken = readRegularUserToken();
    const storedRootToken = readRootAdminToken();

    Promise.all([
      storedUserToken
        ? fetchRegularUserMe(storedUserToken)
            .then((user) => ({ token: storedUserToken, user }))
            .catch(() => {
              clearRegularUserToken();
              return null;
            })
        : Promise.resolve(null),
      storedRootToken
        ? fetchRootAdminMe(storedRootToken)
            .then((user) => ({ token: storedRootToken, user }))
            .catch(() => {
              clearRootAdminToken();
              return null;
            })
        : Promise.resolve(null),
    ]).then(([userOutcome, rootOutcome]) => {
      if (!active) return;
      setRegularSession(userOutcome);
      setRootAdminSession(rootOutcome);
      setHydrating(false);
    });

    return () => {
      active = false;
    };
  }, []);

  useEffect(() => {
    const onUserUnauthorized = () => {
      clearRegularUserToken();
      setRegularSession(null);
    };
    const onRootUnauthorized = () => {
      clearRootAdminToken();
      setRootAdminSession(null);
    };
    window.addEventListener("ei:auth-unauthorized", onUserUnauthorized);
    window.addEventListener("ei:root-admin-unauthorized", onRootUnauthorized);
    return () => {
      window.removeEventListener("ei:auth-unauthorized", onUserUnauthorized);
      window.removeEventListener("ei:root-admin-unauthorized", onRootUnauthorized);
    };
  }, []);

  const loginRegular = useCallback(async (username, password) => {
    const payload = await apiLoginRegularUser(username, password);
    saveRegularUserToken(payload.access_token);
    const sessionObj = {
      token: payload.access_token,
      user: {
        actor_type: "user",
        pid: payload.pid,
        username: payload.username,
        role: payload.role,
        roles: payload.roles || [],
        portals: payload.portals || [],
        portal_roles: payload.portal_roles || {},
        interfaces: payload.interfaces || [],
        default_interface: payload.default_interface || null,
        default_portal: payload.default_portal || null,
        must_change_password: Boolean(payload.must_change_password),
      },
    };
    setRegularSession(sessionObj);
    return sessionObj;
  }, []);

  const logoutRegular = useCallback(async () => {
    const currentToken = readRegularUserToken();
    clearRegularUserToken();
    setRegularSession(null);
    if (currentToken) {
      try {
        await apiLogoutRegularUser(currentToken);
      } catch {
        // Local session cleared; ignore remote revocation error
      }
    }
  }, []);

  const applyRegularSession = useCallback((sessionObj) => {
    setRegularSession(sessionObj);
  }, []);

  const loginRootAdmin = useCallback(async (username, password) => {
    const payload = await apiLoginRootAdmin(username, password);
    saveRootAdminToken(payload.access_token);
    const sessionObj = {
      token: payload.access_token,
      user: {
        actor_type: "root_admin",
        root_admin_id: payload.root_admin_id,
        username: payload.username,
        role: "root_admin",
        roles: ["root_admin"],
        portals: ["root-admin"],
        default_portal: "root-admin",
        must_change_password: Boolean(payload.must_change_password),
      },
    };
    setRootAdminSession(sessionObj);
    return sessionObj;
  }, []);

  const logoutRootAdmin = useCallback(async () => {
    const currentToken = readRootAdminToken();
    clearRootAdminToken();
    setRootAdminSession(null);
    if (currentToken) {
      try {
        await apiLogoutRootAdmin(currentToken);
      } catch {
        // Local session cleared; ignore remote revocation error
      }
    }
  }, []);

  return (
    <AuthContext.Provider
      value={{
        hydrating,
        regularSession,
        rootAdminSession,
        loginRegular,
        logoutRegular,
        applyRegularSession,
        loginRootAdmin,
        logoutRootAdmin,
      }}
    >
      {children}
    </AuthContext.Provider>
  );
}

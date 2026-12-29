const base = (import.meta.env.VITE_API_BASE_URL ?? "/api").replace(/\/+$/, "");

export const nativeLoginEnabled = import.meta.env.VITE_NATIVE_LOGIN_PILOT === "enabled";

export const nativeMode = nativeLoginEnabled
  && typeof window !== "undefined"
  && window.location.pathname === "/native-login";

export function nativeRequest(path: string, options: RequestInit = {}) {
  return fetch(`${base}/auth/native/${path}`, {
    ...options, credentials: "include", cache: "no-store", redirect: "error"
  });
}

export function browserCredentials(legacy: RequestCredentials = "omit"): RequestCredentials {
  return nativeMode ? "include" : legacy;
}

export function bearerHeader(token: string): Record<string, string> {
  return token ? { Authorization: `Bearer ${token}` } : {};
}

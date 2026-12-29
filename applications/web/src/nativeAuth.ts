const base = (import.meta.env.VITE_API_BASE_URL ?? "/api").replace(/\/+$/, "");

export const nativeLoginEnabled = import.meta.env.VITE_NATIVE_LOGIN_PILOT === "enabled";

export function useNativeLogin(location: Pick<Location, "pathname" | "hash">) {
  if (location.pathname === "/native-login") return true;
  const callback = new URLSearchParams(location.hash.slice(1));
  return location.pathname === "/" && !(callback.has("state") && (callback.has("code") || callback.has("error")));
}

export const nativeMode = nativeLoginEnabled
  && typeof window !== "undefined"
  && useNativeLogin(window.location);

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

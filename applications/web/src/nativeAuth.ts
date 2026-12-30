const base = (import.meta.env.VITE_API_BASE_URL ?? "/api").replace(/\/+$/, "");

export function nativeRequest(path: string, options: RequestInit = {}) {
  return fetch(`${base}/auth/native/${path}`, {
    ...options, credentials: "include", cache: "no-store", redirect: "error"
  });
}

export function browserCredentials(): RequestCredentials {
  return "include";
}

export function bearerHeader(token: string): Record<string, string> {
  return token ? { Authorization: `Bearer ${token}` } : {};
}

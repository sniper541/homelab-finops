const base = (import.meta.env.VITE_API_BASE_URL ?? "/api").replace(/\/+$/, "");

export function nativeAuthUrl(path: string) {
  return `${base}/auth/native/${path}`;
}

export function nativeRequest(path: string, options: RequestInit = {}) {
  return fetch(nativeAuthUrl(path), {
    ...options, credentials: "include", cache: "no-store", redirect: "error"
  });
}

export function browserCredentials(): RequestCredentials {
  return "include";
}

export function bearerHeader(token: string): Record<string, string> {
  return token ? { Authorization: `Bearer ${token}` } : {};
}

import { isMiniApp } from "./miniApp";

const base = (import.meta.env.VITE_API_BASE_URL ?? "/api").replace(/\/+$/, "");

export function nativeAuthUrl(path: string) {
  return `${base}/auth/native/${path}`;
}

export function nativeRequest(path: string, options: RequestInit = {}) {
  return fetch(nativeAuthUrl(path), {
    ...options, credentials: "include", cache: "no-store", redirect: "error"
  });
}

export function browserFetch(path: string, options: RequestInit = {}) {
  if (!isMiniApp()) return fetch(path, { ...options, credentials: "include" });
  const headers = new Headers(options.headers);
  headers.set("X-FinOps-MiniApp", "1");
  return fetch(path, { ...options, credentials: "include", headers });
}

export function bearerHeader(token: string): Record<string, string> {
  return token ? { Authorization: `Bearer ${token}` } : {};
}

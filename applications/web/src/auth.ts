import { nativeRequest } from "./nativeAuth";

export class AuthenticationError extends Error {}

export async function logout(forgetBrowser = false) {
  const response = await nativeRequest(forgetBrowser ? "logout?forget_browser=true" : "logout", { method: "POST" });
  if (!response.ok) throw new AuthenticationError("Не удалось завершить сессию.");
}

// Browser sessions are HttpOnly. No credential is available to JavaScript.
export async function getAccessToken(): Promise<string> {
  return "";
}

import { nativeRequest } from "./nativeAuth";

export class AuthenticationError extends Error {}

export async function logout() {
  const response = await nativeRequest("logout", { method: "POST" });
  if (!response.ok) throw new AuthenticationError("Не удалось завершить сессию.");
}

// Browser sessions are HttpOnly. No credential is available to JavaScript.
export async function getAccessToken(): Promise<string> {
  return "";
}

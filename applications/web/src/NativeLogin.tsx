import { useEffect, useState } from "react";
import type { FormEvent } from "react";

const base = (import.meta.env.VITE_API_BASE_URL ?? "/api").replace(/\/+$/, "");

function nativeRequest(path: string, options: RequestInit = {}) {
  return fetch(`${base}/auth/native/${path}`, { ...options, credentials: "include", cache: "no-store" });
}

export default function NativeLogin() {
  const [signedIn, setSignedIn] = useState(false);
  const [pending, setPending] = useState(true);
  const [available, setAvailable] = useState(false);
  const [message, setMessage] = useState("");

  useEffect(() => {
    const controller = new AbortController();
    async function checkSession() {
      try {
        const response = await nativeRequest("session", { signal: controller.signal });
        if (controller.signal.aborted) return;
        setSignedIn(response.ok);
        setAvailable(response.ok || response.status === 401);
        if (!response.ok && response.status !== 401) setMessage("Нативный вход сейчас недоступен.");
      } catch {
        if (!controller.signal.aborted) setMessage("Не удалось проверить сессию.");
      } finally {
        if (!controller.signal.aborted) setPending(false);
      }
    }
    void checkSession();
    return () => controller.abort();
  }, []);

  async function signIn(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const form = event.currentTarget;
    const fields = new FormData(form);
    const body = JSON.stringify({
      email: String(fields.get("email")).trim(),
      password: fields.get("password"),
      code: fields.get("code")
    });
    form.reset();
    setPending(true);
    setMessage("");
    try {
      const response = await nativeRequest("login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body
      });
      if (response.status === 401) {
        setMessage("Не удалось войти. Проверьте адрес, пароль и код.");
      } else if (response.status === 429) {
        setMessage("Слишком много попыток. Попробуйте позже.");
      } else if (response.ok && (await nativeRequest("session")).ok) {
        setSignedIn(true);
      } else {
        setMessage("Не удалось подтвердить сессию. Попробуйте снова.");
      }
    } catch {
      setMessage("Не удалось связаться с FinOps. Попробуйте снова.");
    } finally {
      setPending(false);
    }
  }

  async function signOut() {
    setPending(true);
    setMessage("");
    try {
      const response = await nativeRequest("logout", { method: "POST" });
      if (!response.ok) throw new Error();
      setSignedIn(false);
    } catch {
      setMessage("Не удалось завершить сессию. Попробуйте выйти ещё раз.");
    } finally {
      setPending(false);
    }
  }

  return <main className="link-page"><article aria-busy={pending}>
    <h1>Вход в FinOps</h1>
    {message && <p role="alert">{message}</p>}
    {signedIn && <>
      <p role="status">Нативная сессия подтверждена.</p>
      <button className="ghost-button" type="button" disabled={pending} onClick={signOut}>Выйти</button>
    </>}
    {available && !signedIn && <form onSubmit={signIn}>
      <fieldset disabled={pending}>
        <label>Электронная почта <input name="email" type="email" autoComplete="username" required maxLength={254} /></label>
        <label>Пароль <input name="password" type="password" autoComplete="current-password" required maxLength={1024} /></label>
        <label>Код из приложения <input name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" required /></label>
        <button type="submit">Войти</button>
      </fieldset>
    </form>}
    <p><a href="/">Вернуться к обычному входу</a></p>
  </article></main>;
}

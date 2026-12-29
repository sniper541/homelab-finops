import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { ArrowUpRight, Eye, EyeOff, Wallet } from "lucide-react";

import { nativeRequest } from "./nativeAuth";

export default function NativeLogin({ onSignedIn }: { onSignedIn: () => void }) {
  const [pending, setPending] = useState(true);
  const [available, setAvailable] = useState(false);
  const [codeRequired, setCodeRequired] = useState(true);
  const [message, setMessage] = useState("");
  const [showPassword, setShowPassword] = useState(false);

  useEffect(() => {
    const controller = new AbortController();
    async function checkSession() {
      try {
        const response = await nativeRequest("session", { signal: controller.signal });
        if (controller.signal.aborted) return;
        if (response.ok) onSignedIn();
        if (response.status === 401) {
          const policy = await nativeRequest("policy", { signal: controller.signal });
          if (policy.ok) {
            const { code_required } = await policy.json();
            if (controller.signal.aborted) return;
            setCodeRequired(code_required !== false);
          }
          setAvailable(true);
        }
        if (!response.ok && response.status !== 401) setMessage("Нативный вход сейчас недоступен.");
      } catch {
        if (!controller.signal.aborted) setMessage("Не удалось проверить сессию.");
      } finally {
        if (!controller.signal.aborted) setPending(false);
      }
    }
    void checkSession();
    return () => controller.abort();
  }, [onSignedIn]);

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
    setShowPassword(false);
    setPending(true);
    setMessage("");
    try {
      const response = await nativeRequest("login", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body
      });
      if (response.status === 401) {
        setMessage(codeRequired ? "Не удалось войти. Проверьте адрес, пароль и код." : "Не удалось войти. Проверьте адрес и пароль.");
      } else if (response.status === 429) {
        setMessage("Слишком много попыток. Попробуйте позже.");
      } else if (response.ok && (await nativeRequest("session")).ok) {
        onSignedIn();
      } else {
        setMessage("Не удалось подтвердить сессию. Попробуйте снова.");
      }
    } catch {
      setMessage("Не удалось связаться с FinOps. Попробуйте снова.");
    } finally {
      setPending(false);
    }
  }

  return <main className="welcome-page native-login-page">
    <div className="access-scene" aria-hidden="true"><i /><i /><i /></div>
    <a className="welcome-logo" href="/" aria-label="FinOps — главная"><Wallet /><span>FinOps<span className="welcome-logo-dot">.</span></span></a>
    <section className="welcome-auth native-login-panel" aria-labelledby="native-login-title" aria-busy={pending}>
      <h2 id="native-login-title">Вход в FinOps</h2>
      <p className="welcome-auth-description">Войдите, чтобы вернуться к своим финансам.</p>
      {message && <p className="welcome-error" role="alert">{message}</p>}
      {available && <form onSubmit={signIn}>
        <fieldset className="auth-form native-login-fields" disabled={pending}>
          <label htmlFor="native-email">
            Электронная почта
            <input id="native-email" name="email" type="email" autoComplete="username" required maxLength={254} />
          </label>
          <div className="native-login-password">
            <label htmlFor="native-password">
              Пароль FinOps
              <input id="native-password" name="password" type={showPassword ? "text" : "password"} autoComplete="current-password" required maxLength={1024} />
            </label>
            <button type="button" onClick={() => setShowPassword(value => !value)}
              aria-label={showPassword ? "Скрыть пароль" : "Показать пароль"} aria-controls="native-password">
              {showPassword ? <EyeOff aria-hidden="true" size={18} /> : <Eye aria-hidden="true" size={18} />}
            </button>
          </div>
          {codeRequired && <label htmlFor="native-code">
            Шестизначный код из приложения
            <input id="native-code" name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} required />
          </label>}
          <button className="welcome-sign-in" type="submit">{pending ? "Входим…" : "Войти"}<ArrowUpRight aria-hidden="true" /></button>
        </fieldset>
      </form>}
      <p className="native-login-return"><a href="/">Вернуться к обычному входу</a></p>
    </section>
  </main>;
}

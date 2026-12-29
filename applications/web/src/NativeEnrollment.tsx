import { useState } from "react";
import type { FormEvent } from "react";
import { getAccessToken, keycloak } from "./auth";

const api = import.meta.env.VITE_API_BASE_URL ?? "/api";
type Step = "enroll" | "totp/setup" | "totp/confirm";

export default function NativeEnrollment() {
  const [secret, setSecret] = useState("");
  const [message, setMessage] = useState("");
  const [pending, setPending] = useState(false);

  async function submit(event: FormEvent<HTMLFormElement>, step: Step) {
    event.preventDefault();
    if (pending) return;
    const form = event.currentTarget;
    const fields = Object.fromEntries(new FormData(form));
    form.reset();
    setPending(true);
    setMessage("");
    try {
      const token = await getAccessToken();
      const response = await fetch(api + "/auth/migration/" + step, {
        method: "POST", cache: "no-store", credentials: "omit", redirect: "error",
        headers: { Authorization: "Bearer " + token, "Content-Type": "application/json" },
        ...(step === "totp/setup" ? {} : { body: JSON.stringify(fields) })
      });
      if (response.status === 403) {
        setMessage("Подтвердите текущий вход через MFA и повторите шаг.");
      } else if (response.status === 409) {
        setMessage(step === "enroll" ? "Если пароль уже задан, перейдите к настройке приложения."
          : "Не удалось выполнить настройку. Проверьте код или начните настройку заново.");
      } else if (!response.ok) {
        setMessage("Шаг недоступен. Попробуйте позже.");
      } else if (step === "totp/setup") {
        const result: { secret: string } = await response.json();
        setSecret(result.secret);
      } else if (step === "totp/confirm") {
        setSecret("");
        setMessage("Приложение подтверждено. Теперь можно открыть новый вход.");
      } else {
        setMessage("Пароль сохранён. Теперь настройте приложение для кодов.");
      }
    } catch {
      setMessage("Не удалось выполнить запрос. Повторите попытку.");
    } finally {
      setPending(false);
    }
  }

  return <section aria-labelledby="native-enrollment">
    <h2 id="native-enrollment">Настроить новый вход</h2>
    <p>Используйте подтверждённую почту текущего профиля.</p>
    <button type="button" disabled={pending} onClick={() => {
      void keycloak.login({ prompt: "login", maxAge: 0, acr: { values: ["2"], essential: true } })
        .catch(() => setMessage("Не удалось открыть подтверждение MFA."));
    }}>Подтвердить текущий вход</button>
    <form onSubmit={event => void submit(event, "enroll")}>
      <label>Новый пароль <input name="password" type="password" autoComplete="new-password" minLength={15} maxLength={1024} required /></label>
      <button disabled={pending}>Сохранить пароль</button>
    </form>
    <form onSubmit={event => void submit(event, "totp/setup")}>
      <button disabled={pending}>Настроить приложение для кодов</button>
    </form>
    {secret && <form onSubmit={event => void submit(event, "totp/confirm")}>
      <p>Добавьте в приложение ключ <code>{secret}</code>.</p>
      <label>Код из приложения <input name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" required /></label>
      <button disabled={pending}>Подтвердить код</button>
    </form>}
    {message && <p role="status">{message}</p>}
    <a href="/native-login">Открыть новый вход</a>
  </section>;
}

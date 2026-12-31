import { useEffect, useState } from "react";
import type { FormEvent } from "react";
import { ArrowUpRight, ChartNoAxesCombined, Eye, EyeOff, Send, Wallet } from "lucide-react";

import { EntryGlassButton, EntryGlassCard, GlassDetailSetting, useEntryGlass } from "./EntryGlass";
import { nativeAuthUrl, nativeRequest } from "./nativeAuth";

export default function NativeLogin({ onSignedIn }: { onSignedIn: () => void }) {
  const preference = useEntryGlass();
  const { effects } = preference;
  const [pending, setPending] = useState(true);
  const [available, setAvailable] = useState(false);
  const [awaitingCode, setAwaitingCode] = useState(false);
  const [rememberBrowser, setRememberBrowser] = useState(true);
  const [message, setMessage] = useState(() =>
    new URLSearchParams(location.search).get("telegram") === "failed"
      ? "Не удалось войти через Telegram. Попробуйте ещё раз."
      : ""
  );
  const [telegramEnabled, setTelegramEnabled] = useState(false);
  const [recoveryEnabled, setRecoveryEnabled] = useState(false);
  const [showPassword, setShowPassword] = useState(false);
  const [help, setHelp] = useState<"telegram" | "register" | "recovery" | null>(null);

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
            const { telegram_enabled, telegram_recovery_enabled } = await policy.json();
            if (controller.signal.aborted) return;
            setTelegramEnabled(telegram_enabled === true);
            setRecoveryEnabled(telegram_recovery_enabled === true);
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
    const body = JSON.stringify(awaitingCode
      ? { code: fields.get("code"), remember: rememberBrowser }
      : { email: String(fields.get("email")).trim(), password: fields.get("password") });
    form.reset();
    setShowPassword(false);
    setPending(true);
    setMessage("");
    try {
      const response = await nativeRequest(awaitingCode ? "login/totp" : "login/start", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body
      });
      if (response.status === 202) {
        setAwaitingCode(true);
      } else if (response.status === 409 && awaitingCode) {
        setAwaitingCode(false);
        setMessage("Начните вход заново. Предыдущий запрос кода больше не действует.");
      } else if (response.status === 401) {
        setMessage(awaitingCode ? "Код не подошёл. Попробуйте ещё раз." : "Не удалось войти. Проверьте адрес и пароль.");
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

  return <main className="welcome-page">
    <div className="access-scene" aria-hidden="true"><i /><i /><i /></div>
    <header className="welcome-header">
      <a className="welcome-logo" href="/" aria-label="FinOps — главная"><Wallet /><span>FinOps<span className="welcome-logo-dot">.</span></span></a>
      <span className="welcome-owner">by Sniper541</span>
    </header>
    <div className="welcome-layout">
      <section className="welcome-story" aria-labelledby="welcome-title">
        <h1 id="welcome-title">Ваши финансы.<br /><span>В ясной картине.</span></h1>
        <p>Записывайте доходы и расходы, следите за остатками на счетах и смотрите, на что уходят деньги.</p>
        <EntryGlassCard effects={effects}><div className="welcome-ledger" aria-label="Возможности FinOps">
          <div><Wallet aria-hidden="true" /><span>Баланс</span><span>Остатки на счетах</span></div>
          <div><ChartNoAxesCombined aria-hidden="true" /><span>Аналитика</span><span>Доходы и расходы</span></div>
          <div><ArrowUpRight aria-hidden="true" /><span>История</span><span>Все операции</span></div>
        </div></EntryGlassCard>
      </section>
      <section className="welcome-auth native-login-panel" aria-labelledby="native-login-title" aria-busy={pending} data-glass-skip="">
        <h2 id="native-login-title">{awaitingCode ? "Подтвердите вход" : "Вход в FinOps"}</h2>
        <p className="welcome-auth-description">{awaitingCode
          ? "Введите текущий код из приложения-аутентификатора."
          : "Войдите, чтобы вернуться к своим финансам."}</p>
        {message && <p className="welcome-error" role="alert">{message}</p>}
        {available && <form key={awaitingCode ? "otp" : "password"} onSubmit={signIn}>
          <fieldset className="auth-form native-login-fields" disabled={pending}>
            {awaitingCode ? <>
              <label htmlFor="native-code">
                Шестизначный код
                <input id="native-code" name="code" inputMode="numeric" autoComplete="one-time-code" pattern="[0-9]{6}" maxLength={6} required autoFocus />
              </label>
              <label className="native-remember">
                <input type="checkbox" checked={rememberBrowser} onChange={(event) => setRememberBrowser(event.target.checked)} />
                Запомнить этот браузер на 7 дней
              </label>
            </> : <>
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
            </>}
            <EntryGlassButton effects={effects} className="welcome-sign-in" type="submit" disabled={pending}>
              {pending ? "Проверяем…" : awaitingCode ? "Подтвердить" : "Продолжить"}<ArrowUpRight aria-hidden="true" />
            </EntryGlassButton>
          </fieldset>
        </form>}
        {available && awaitingCode && <div className="native-login-return">
          <button type="button" disabled={pending} onClick={() => {
            setAwaitingCode(false);
            setMessage("");
          }}>К вводу логина и пароля</button>
        </div>}
        {available && !awaitingCode && <>
          {telegramEnabled
            ? <a className="welcome-telegram" href={nativeAuthUrl("telegram")}>
                <Send aria-hidden="true" size={18} />Войти через Telegram
              </a>
            : <button className="welcome-telegram" type="button" onClick={() => setHelp("telegram")}>
                <Send aria-hidden="true" size={18} />Войти через Telegram
              </button>}
          <div className="native-login-return">
            <button type="button" onClick={() => setHelp("register")}>Зарегистрироваться</button>
            <button type="button" onClick={() => setHelp("recovery")}>Восстановить пароль</button>
          </div>
          <div className="native-login-help" role="status">
            {help === "telegram" && "Вход через Telegram пока недоступен. Войдите по электронной почте и паролю FinOps."}
            {help === "register" && "Регистрация через сайт пока закрыта."}
            {help === "recovery" && (recoveryEnabled
              ? <>Для связанного профиля <a href="https://t.me/sniper541_finops_bot?start=recovery">получите ссылку в Telegram</a>.</>
              : "Восстановление пароля пока недоступно.")}
          </div>
        </>}
      </section>
    </div>
    <footer className="welcome-bottom">
      <span>FinOps · Личный кабинет</span>
      <GlassDetailSetting preference={preference} />
    </footer>
  </main>;
}

export function PasswordRecovery({ token }: { token: string }) {
  const [pending, setPending] = useState(false);
  const [done, setDone] = useState(false);
  const [error, setError] = useState("");

  async function submit(event: FormEvent<HTMLFormElement>) {
    event.preventDefault();
    if (pending) return;
    const values = new FormData(event.currentTarget);
    const password = values.get("password");
    if (password !== values.get("confirmation")) {
      setError("Пароли должны совпадать.");
      return;
    }
    setError("");
    setPending(true);
    try {
      const response = await nativeRequest("password-recovery", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ token, password }),
      });
      if (response.status === 204) setDone(true);
      else if (response.status === 409) setError("Запросите новую ссылку в Telegram.");
      else if (response.status === 422) setError("Пароль должен содержать не менее 15 символов и занимать до 1024 байт.");
      else setError("Не удалось обновить пароль. Попробуйте ещё раз.");
    } catch {
      setError("Не удалось подключиться к FinOps. Попробуйте ещё раз.");
    } finally {
      setPending(false);
    }
  }

  return <main className="link-page"><article aria-busy={pending}>
    <h1>{done ? "Пароль обновлён" : "Новый пароль FinOps"}</h1>
    {error && <p role="alert">{error}</p>}
    {!done && <form onSubmit={submit}>
      <fieldset className="auth-form native-login-fields" disabled={pending}>
        <label>Новый пароль<input name="password" type="password" autoComplete="new-password" minLength={15} maxLength={1024} required /></label>
        <label>Повторите пароль<input name="confirmation" type="password" autoComplete="new-password" minLength={15} maxLength={1024} required /></label>
        <button type="submit">{pending ? "Сохраняем…" : "Сохранить пароль"}</button>
      </fieldset>
    </form>}
    <a href="/">Вернуться ко входу</a>
  </article></main>;
}

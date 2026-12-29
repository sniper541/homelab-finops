import { useState } from "react";
import { ArrowUpRight, ChartNoAxesCombined, Send, Wallet } from "lucide-react";
import { login } from "./auth";
import { nativeLoginEnabled } from "./nativeAuth";

export default function AuthScreen({ message }: { message: string }) {
  const [pending, setPending] = useState<"standard" | "telegram" | null>(null);
  const [error, setError] = useState("");
  async function signIn(provider: "standard" | "telegram") {
    if (pending) return;
    setPending(provider);
    setError("");
    try { await login(provider === "telegram" ? "telegram" : undefined); }
    catch { setError("Не удалось открыть вход. Проверьте соединение и повторите попытку."); setPending(null); }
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
        <div className="welcome-ledger" aria-label="Возможности FinOps">
          <div><Wallet aria-hidden="true" /><span>Баланс</span><span>Всё под контролем</span></div>
          <div><ChartNoAxesCombined aria-hidden="true" /><span>Аналитика</span><span>Видеть главное</span></div>
          <div><ArrowUpRight aria-hidden="true" /><span>История</span><span>Каждая операция</span></div>
        </div>
      </section>
      <section className="welcome-auth" aria-labelledby="sign-in-title" aria-busy={!!pending}>
        <h2 id="sign-in-title">Всё начинается с входа</h2>
        <p className="welcome-auth-description">Войдите, чтобы открыть личный кабинет FinOps.</p>
        {(error || message) && <p className="welcome-error" role="alert">{error || message}</p>}
        {nativeLoginEnabled
          ? <a className="welcome-sign-in" href="/native-login">Войти<ArrowUpRight aria-hidden="true" /></a>
          : <button type="button" className="welcome-sign-in" disabled={!!pending} onClick={() => signIn("standard")}>{pending === "standard" ? "Открываем вход…" : "Войти"}<ArrowUpRight aria-hidden="true" /></button>}
        <button type="button" className="welcome-telegram" disabled={!!pending} onClick={() => signIn("telegram")}>
          <Send aria-hidden="true" size={18} />
          {pending === "telegram" ? "Открываем Telegram…" : "Войти через Telegram"}
        </button>
        {nativeLoginEnabled && <p className="native-login-return">
          <button type="button" disabled={!!pending} onClick={() => signIn("standard")}>
            {pending === "standard" ? "Открываем вход…" : "Войти через Keycloak"}
          </button>
        </p>}
      </section>
    </div>
    <footer className="welcome-bottom"><span>FinOps · Личный кабинет</span><span>Ваши данные — только для вас</span></footer>
  </main>;
}

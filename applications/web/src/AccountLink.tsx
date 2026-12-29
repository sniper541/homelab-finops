import { bearerHeader, browserCredentials, nativeMode } from "./nativeAuth";
import { useEffect, useRef, useState } from "react";
import { getAccessToken, keycloak } from "./auth";
import "./personal.css";

type Action = "start" | "accept" | "confirm" | "cancel";
const valid = /^[A-Za-z0-9_-]{32}$/;
const api = import.meta.env.VITE_API_BASE_URL ?? "/api";

export async function exchange(action: Action, input: string, signal: AbortSignal) {
  const withCode = action === "accept" || action === "confirm";
  if (withCode && !valid.test(input)) throw new Error("Проверьте код из личного чата с ботом.");
  const token = await getAccessToken();
  const response = await fetch(api + "/link/" + action, {
    method:"POST", cache:"no-store", credentials:browserCredentials(), redirect:"error", signal,
    headers:{"Content-Type":"application/json", ...bearerHeader(token)},
    body: JSON.stringify(withCode ? {code:input} : {})
  });
  if (response.status === 403 || response.status === 401)
    throw new Error("Для привязки нужен свежий вход. Выйдите и войдите снова.");
  if (response.status === 409)
    throw new Error("Проверьте код и срок действия. Два существующих профиля объединить нельзя.");
  if (!response.ok || response.headers.get("content-type")?.split(";")[0] !== "application/json")
    throw new Error("Привязка сейчас недоступна.");
  const result = await response.json();
  if (action === "start" || action === "accept") {
    if (typeof result?.code === "string" && valid.test(result.code)) return result.code as string;
  } else if (result?.linked === (action === "confirm")) return "";
  throw new Error("Не удалось проверить результат. Проверьте привязку перед повтором.");
}

export default function AccountLink({owner}: {owner:boolean}) {
  const [code,setCode] = useState("");
  const [input,setInput] = useState("");
  const [error,setError] = useState("");
  const [busy,setBusy] = useState(false);
  const pending = useRef<AbortController|null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => {
    if (!code && !input) return;
    const clear = () => { setInput(""); setCode(""); };
    const timer = setTimeout(clear, 180000);
    window.addEventListener("pagehide", clear);
    return () => { clearTimeout(timer); window.removeEventListener("pagehide", clear); };
  },[code,Boolean(input)]);
  async function submit(action: Action) {
    if (pending.current) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(true);
    setError("");
    try {
      const next = await exchange(action,input.trim(),controller.signal);
      if (controller.signal.aborted || (!nativeMode && !keycloak.authenticated)) return;
      setCode(next);
      setInput("");
      if (action === "confirm") window.location.reload();
    } catch (e) {
      if (!controller.signal.aborted) setError(e instanceof Error && !(e instanceof TypeError)
        ? e.message : "Проверьте связь и состояние профиля перед повтором.");
    } finally { pending.current = null; setBusy(false); }
  }
  return <section className="account-link" aria-busy={busy}>
    <p>Привязка откроет доступ ко всем операциям. Используйте только свой аккаунт и личный чат с @sniper541_finops_bot. Никому не передавайте коды. На оба шага есть 3 минуты.</p>
    {owner && !code && <>
      <p>Сначала <a href="https://t.me/sniper541_finops_bot?start=connect" target="_blank" rel="noopener noreferrer">откройте бота для привязки</a>. Обычный /start создаёт отдельный профиль.</p>
      <button className="ghost-button" disabled={busy} onClick={() => submit("start")}>Связать с Telegram</button>
    </>}
    {!owner && !code && <p>Откройте существующий профиль в боте и отправьте /link. Для отмены используйте /linkcancel.</p>}
    {code && <><p>Отправьте боту эту команду целиком</p>
      <code dir="ltr">{owner ? "/linkaccept " : "/linkconfirm "}{code}</code></>}
    {(owner ? !!code : !code) && <form onSubmit={event => {
      event.preventDefault();
      void submit(owner ? "confirm" : "accept");
    }}>
      <label>{owner ? "Ответный код бота" : "Код из бота"}
        <input type="text" autoComplete="off" autoCapitalize="none" spellCheck={false}
          disabled={busy} value={input} onChange={event => setInput(event.target.value)} />
      </label>
      <button className="ghost-button" disabled={busy || !valid.test(input.trim())}>
        {owner ? "Подтвердить привязку" : "Получить ответный код"}
      </button>
    </form>}
    {owner && code && <button className="ghost-button" disabled={busy} onClick={() => submit("cancel")}>Отменить запрос</button>}
    {!owner && code && <button className="ghost-button" onClick={() => window.location.reload()}>Проверить доступ после подтверждения</button>}
    {error && <p role="alert">{error}</p>}
  </section>;
}

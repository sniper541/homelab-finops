import { bearerHeader, browserCredentials, nativeMode } from "./nativeAuth";
import AccountLink from "./AccountLink";
import { useEffect, useRef, useState } from "react";
import { Download, Fingerprint } from "lucide-react";
import { getAccessToken, keycloak } from "./auth";
import "./personal.css";

const api = import.meta.env.VITE_API_BASE_URL ?? "/api";

export async function personalRequest(path: "/auth/me" | "/me/ledger.json", signal: AbortSignal) {
  const token = await getAccessToken();
  const response = await fetch(api + path, {
    signal, cache: "no-store", redirect: "error", credentials: browserCredentials(),
    headers: { ...bearerHeader(token), Accept: "application/json" }
  });
  if (response.status === 413) throw new Error("Слишком большой объём данных. Файл не создан.");
  if (response.status === 429) throw new Error("Уже идёт выгрузка. Повторите через несколько секунд.");
  if ([401,403].includes(response.status)) throw new Error("Проверьте доступ и войдите снова.");
  if (!response.ok || response.headers.get("content-type")?.split(";")[0] !== "application/json")
    throw new Error("Не удалось получить данные. Попробуйте позже.");
  return response;
}

export function linkMessage(id: unknown) {
  if (id === null) return "Telegram не привязан к этому профилю.";
  if (typeof id !== "number" || !Number.isSafeInteger(id) || id <= 0)
    throw new Error("Не удалось проверить привязку.");
  return "Telegram ID · " + id;
}

export default function PersonalData() {
  const [unlinked,setUnlinked] = useState(false);
  const [identity,setIdentity] = useState("");
  const [error,setError] = useState("");
  const [busy,setBusy] = useState("");
  const pending = useRef<AbortController | null>(null);
  useEffect(() => () => pending.current?.abort(), []);
  useEffect(() => {
    if (!identity) return;
    const timer = window.setTimeout(() => setIdentity(""), 30000);
    const hide = () => { if (document.hidden) setIdentity(""); };
    document.addEventListener("visibilitychange", hide);
    return () => { clearTimeout(timer); document.removeEventListener("visibilitychange", hide); };
  },[identity]);

  async function run(action: "export" | "profile") {
    if (pending.current) return;
    setError("");
    setIdentity("");
    if (action === "profile" && identity) return;
    const controller = new AbortController();
    pending.current = controller;
    setBusy(action);
    try {
      const response = await personalRequest(action === "profile" ? "/auth/me" : "/me/ledger.json", controller.signal);
      if (action === "profile") {
        const profile = await response.json();
        if (!controller.signal.aborted && (nativeMode || keycloak.authenticated) && !document.hidden)
          {
            setIdentity(linkMessage(profile.telegram_id));
            setUnlinked(profile.telegram_id === null);
          }
      } else {
        const file = await response.blob();
        if (controller.signal.aborted || (!nativeMode && !keycloak.authenticated)) return;
        const link = document.createElement("a");
        link.href = URL.createObjectURL(file);
        link.download = "finops-" + new Date().toISOString().slice(0,10) + ".json";
        try { link.click(); }
        finally { window.setTimeout(() => URL.revokeObjectURL(link.href), 30000); }
      }
    } catch (e) {
      if (!controller.signal.aborted)
        setError(e instanceof Error && !(e instanceof TypeError) ? e.message : "Проверьте соединение и повторите попытку.");
    } finally {
      pending.current = null;
      if (!controller.signal.aborted) setBusy("");
    }
  }

  return <section className="personal-data" aria-label="Мои данные">
    <article>
      <h2>Привязка Telegram</h2>
      <p>Сравните ID с ответом на /settings в личном чате с ботом. При несовпадении не вводите финансовые данные.</p>
      {unlinked && <AccountLink owner />}
      {identity && <strong role="status">{identity}</strong>}
      <button className="ghost-button" disabled={!!busy} onClick={() => run("profile")}>
        <Fingerprint aria-hidden="true"/>{identity ? "Скрыть" : busy === "profile" ? "Проверяем…" : "Показать привязку"}
      </button>
    </article>
    <article>
      <h2>Мои данные</h2>
      <p>Счета, категории, операции и переводы за всё время. До 10 000 записей и 4 МиБ. Файл содержит личные данные и не защищён паролем.</p>
      <button className="ghost-button" disabled={!!busy} onClick={() => run("export")}>
        <Download aria-hidden="true"/>{busy === "export" ? "Готовим файл…" : "Скачать JSON"}
      </button>
    </article>
    {error && <p role="alert">{error}</p>}
  </section>;
}

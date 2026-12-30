import { useEffect, useState } from "react";
import { startMiniApp, telegramApp } from "./miniApp";

export function MiniAppEntry({ onSignedIn, closed }: { onSignedIn: () => void; closed: boolean }) {
  const [state, setState] = useState<"opening" | "browser" | "failed">("opening");

  useEffect(() => {
    if (closed) return;
    let active = true;
    void startMiniApp().then(result => {
      if (!active) return;
      if (result === "signed-in") onSignedIn();
      else setState(result);
    });
    return () => { active = false; };
  }, [closed, onSignedIn]);

  return <main className="link-page"><article>
    <h1>FinOps в Telegram</h1>
    {closed ? <p>Откройте кабинет заново через меню бота.</p> :
      state === "opening" ? <p role="status">Проверяем вход…</p> :
      <p role="alert">Откройте кабинет кнопкой в личном чате с ботом.</p>}
    {(closed || state !== "opening") && (telegramApp()?.initData ?
      <button className="ghost-button" onClick={() => telegramApp()?.close()}>Закрыть</button> :
      <a className="ghost-button" href="/">Открыть в браузере</a>)}
  </article></main>;
}

export function MiniAppFullscreen() {
  const app = telegramApp();
  const [fullscreen, setFullscreen] = useState(() => Boolean(app?.isFullscreen));
  useEffect(() => {
    if (!app?.isVersionAtLeast?.("8.0")) return;
    const update = () => setFullscreen(Boolean(app.isFullscreen));
    app.onEvent("fullscreenChanged", update);
    return () => app.offEvent("fullscreenChanged", update);
  }, [app]);
  if (!app?.isVersionAtLeast?.("8.0") || !app.requestFullscreen || !app.exitFullscreen) return null;
  return <button className="ghost-button" type="button" aria-pressed={fullscreen}
    onClick={() => fullscreen ? app.exitFullscreen?.() : app.requestFullscreen?.()}>
    {fullscreen ? "Свернуть" : "На весь экран"}
  </button>;
}

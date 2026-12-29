import React from "react";
import { createRoot } from "react-dom/client";
import App from "./App";
import NativeLogin from "./NativeLogin";
import { initializeAuth } from "./auth";
import "./styles.css";
import "./brand.css";
import "./welcome.css";

const root = createRoot(document.getElementById("root")!);
if (import.meta.env.VITE_NATIVE_LOGIN_PILOT === "enabled" && window.location.pathname === "/native-login") {
  root.render(<React.StrictMode><NativeLogin /></React.StrictMode>);
} else {
  root.render(<main className="session-loading"><span>FinOps.</span><p role="status">Проверяем сессию…</p></main>);

  // Initialize before React mounts, so callbacks and StrictMode cannot start a second flow.
  initializeAuth().then(() => {
    root.render(<React.StrictMode><App /></React.StrictMode>);
  }).catch(() => {
    root.render(
      <main>
        <p role="alert">Не удалось проверить сессию. Проверьте соединение и повторите попытку.</p>
        <button type="button" onClick={() => window.location.reload()}>Повторить</button>
      </main>
    );
  });
}

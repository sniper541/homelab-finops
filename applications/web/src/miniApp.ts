type TelegramEvent = "activated" | "fullscreenChanged" | "viewportChanged";

type TelegramApp = {
  initData: string;
  ready: () => void;
  expand: () => void;
  close: () => void;
  isVersionAtLeast?: (version: string) => boolean;
  isFullscreen?: boolean;
  requestFullscreen?: () => void;
  exitFullscreen?: () => void;
  onEvent: (event: TelegramEvent, handler: () => void) => void;
  offEvent: (event: TelegramEvent, handler: () => void) => void;
  BackButton?: {
    show: () => void;
    hide: () => void;
    onClick: (handler: () => void) => void;
    offClick: (handler: () => void) => void;
  };
};

export function isMiniApp() {
  return typeof location !== "undefined" && location.pathname === "/miniapp";
}

export function telegramApp() {
  return (window as Window & { Telegram?: { WebApp?: TelegramApp } }).Telegram?.WebApp;
}

function loadTelegram(): Promise<TelegramApp | undefined> {
  const existing = telegramApp();
  if (existing) return Promise.resolve(existing);
  return new Promise(resolve => {
    const script = document.createElement("script");
    function finish(app?: TelegramApp) {
      window.clearTimeout(timeout);
      script.remove();
      resolve(app);
    }
    const timeout = window.setTimeout(finish, 8000);
    script.src = "https://telegram.org/js/telegram-web-app.js";
    script.referrerPolicy = "no-referrer";
    script.addEventListener("load", () => finish(telegramApp()), { once: true });
    script.addEventListener("error", () => finish(), { once: true });
    document.head.append(script);
  });
}

const base = (import.meta.env.VITE_API_BASE_URL ?? "/api").replace(/\/+$/, "");

function miniAppPost(path: "launch" | "resume" | "logout", initData?: string) {
  return fetch(`${base}/auth/miniapp/${path}`, {
    method: "POST",
    credentials: "include",
    cache: "no-store",
    redirect: "error",
    ...(initData ? { headers: { "Content-Type": "application/json" }, body: JSON.stringify({ init_data: initData }) } : {})
  });
}

let startup: Promise<"signed-in" | "browser" | "failed"> | undefined;

export function startMiniApp() {
  return startup ??= signIn();
}

async function signIn(): Promise<"signed-in" | "browser" | "failed"> {
  document.documentElement.dataset.miniapp = "";
  const viewport = document.querySelector<HTMLMetaElement>('meta[name="viewport"]');
  if (viewport) viewport.content += ", viewport-fit=cover";
  const app = await loadTelegram();
  if (!app) return "failed";
  const initData = app.initData;
  if (!initData) return "browser";
  if (new URLSearchParams(location.hash.slice(1)).has("tgWebAppData")) {
    history.replaceState(null, "", location.pathname + location.search);
  }
  app.ready();
  app.expand();
  try {
    const resumed = await miniAppPost("resume", initData);
    if (resumed.ok) return "signed-in";
    if (resumed.status === 401 && (await miniAppPost("launch", initData)).ok) return "signed-in";
  } catch {
    return "failed";
  }
  return "failed";
}

export async function logoutMiniApp() {
  return (await miniAppPost("logout")).ok;
}

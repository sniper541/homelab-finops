import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
vi.mock("./auth", () => ({ login: vi.fn() }));
import AuthScreen from "./AuthScreen";
import { nativeLoginEnabled } from "./nativeAuth";

describe("Central SSO entry", () => {
  it("offers SSO without collecting or embedding credentials", () => {
    const markup = renderToStaticMarkup(<AuthScreen message="" />);
    expect(markup).toContain(">Войти<");
    expect(markup).toContain("Войти через Telegram");
    expect(markup).not.toMatch(/Скоро|disabled|oauth\.telegram|workers\.dev/);
    expect(markup).not.toMatch(/<input|<form|<iframe/);
  });
  it("makes native login the main entry when enabled and retains the legacy fallback", () => {
    const markup = renderToStaticMarkup(<AuthScreen message="" />);
    if (nativeLoginEnabled) {
      expect(markup).toContain('class="welcome-sign-in" href="/native-login"');
      expect(markup).toContain("Войти через Keycloak");
    } else {
      expect(markup).not.toContain('href="/native-login"');
      expect(markup).not.toContain("Войти через Keycloak");
    }
  });
  it("preserves session failure feedback", () => {
    const markup = renderToStaticMarkup(<AuthScreen message="Сессия истекла" />);
    expect(markup).toContain('role="alert"');
    expect(markup).toContain("Сессия истекла");
  });
});

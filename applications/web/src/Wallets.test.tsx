import { describe, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
vi.mock("./auth", () => ({ getAccessToken: vi.fn() }));
import Wallets, { moneyText } from "./Wallets";

describe("wallet balances", () => {
  it("preserves minor units without floating point conversion", () => {
    expect(moneyText("-12345678901234.0100","RUB")).toBe("-12 345 678 901 234,01₽");
    expect(moneyText("0.0000","USD")).toBe("0 USD");
    expect(moneyText("500.00","RUB")).toBe("500₽");
  });
  it("does not render a fabricated amount or transfer action before loading", () => {
    const markup=renderToStaticMarkup(<Wallets refresh={{}}/>);
    expect(markup).toContain("Загружаем счета");
    expect(markup).not.toContain("Перевести");
    expect(markup).not.toContain("0₽");
  });
});

import { afterEach, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
vi.mock("./auth", () => ({ getAccessToken: async () => "synthetic" }));
import AccountLink, {exchange} from "./AccountLink";

afterEach(() => vi.unstubAllGlobals());
const code = "x".repeat(32);
const signal = new AbortController().signal;

it("separates the two directions and never auto-links", () => {
  const fetcher = vi.fn();
  vi.stubGlobal("fetch",fetcher);
  expect(renderToStaticMarkup(<AccountLink owner />)).toContain("Связать с Telegram");
  expect(renderToStaticMarkup(<AccountLink owner={false}/>)).toContain("Код из бота");
  expect(fetcher).not.toHaveBeenCalled();
});
it("sends a proof only in a POST body and refuses redirects", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({code}));
  vi.stubGlobal("fetch",fetcher);
  expect(await exchange("accept",code,signal)).toBe(code);
  expect(fetcher).toHaveBeenCalledWith(expect.stringMatching(/\/link\/accept$/), expect.objectContaining({
    method:"POST", body:JSON.stringify({code}), cache:"no-store", redirect:"error", credentials:"include"
  }));
  await expect(exchange("accept","bad",signal)).rejects.toThrow();
  expect(fetcher).toHaveBeenCalledTimes(1);
});
it.each([200,401,403,409,503])("rejects malformed or denied confirmation %i", async status => {
  vi.stubGlobal("fetch",vi.fn().mockResolvedValue(Response.json({linked:false},{status})));
  await expect(exchange("confirm",code,signal)).rejects.toThrow();
});

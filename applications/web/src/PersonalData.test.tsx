import { afterEach, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
vi.mock("./auth", () => ({ getAccessToken: async () => "synthetic" }));
import PersonalData, { linkMessage, personalRequest } from "./PersonalData";

afterEach(() => vi.unstubAllGlobals());

it("requires a user action for either private operation", () => {
  const fetcher = vi.fn();
  vi.stubGlobal("fetch",fetcher);
  expect(renderToStaticMarkup(<PersonalData/>)).toContain("Скачать JSON");
  expect(fetcher).not.toHaveBeenCalled();
  expect(linkMessage(123456)).toContain("123456");
  expect(linkMessage(null)).toContain("не привязан");
  expect(() => linkMessage(undefined)).toThrow();
});

it("uses bearer, rejects redirects and excludes browser cookies", async () => {
  const fetcher = vi.fn().mockResolvedValue(Response.json({}));
  vi.stubGlobal("fetch",fetcher);
  await personalRequest("/me/ledger.json",new AbortController().signal);
  expect(fetcher).toHaveBeenCalledWith(expect.stringMatching(/\/me\/ledger\.json$/),expect.objectContaining({
    redirect:"error", cache:"no-store", credentials:"include",
    headers:{Authorization:"Bearer synthetic",Accept:"application/json"}
  }));
});

it.each([200,401,403,413,429,503])("rejects HTML or error response %i", async status => {
  vi.stubGlobal("fetch",vi.fn().mockResolvedValue(new Response("html",{status})));
  await expect(personalRequest("/me/ledger.json",new AbortController().signal)).rejects.toThrow();
});

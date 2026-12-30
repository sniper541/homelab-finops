import {expect,it,vi,afterEach} from "vitest";
import {nativeRequest} from "./nativeAuth";

afterEach(() => {vi.unstubAllGlobals();});
it("requires cookies and rejects redirects even with conflicting options", async () => {
  const request = vi.fn();
  vi.stubGlobal("fetch", request);
  await nativeRequest("session", {credentials:"omit",redirect:"follow"});
  expect(request).toHaveBeenCalledWith(expect.stringMatching(/auth\/native\/session$/),
    {credentials:"include",redirect:"error",cache:"no-store"});
});

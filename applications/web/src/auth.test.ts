import {expect, it, vi, afterEach} from "vitest";
import {AuthenticationError, logout} from "./auth";

afterEach(() => {vi.unstubAllGlobals();});
it("fails visibly if server logout fails", async () => {
  vi.stubGlobal("fetch", vi.fn().mockResolvedValue({ok:false}));
  await expect(logout()).rejects.toThrow(AuthenticationError);
});

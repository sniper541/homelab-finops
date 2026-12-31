import {it,expect,vi,afterEach} from "vitest";
import {renderToStaticMarkup} from "react-dom/server";
vi.mock("./auth",()=>({getAccessToken:async()=>"synthetic"}));
import ProfileSettings,{personalApi} from "./ProfileSettings";
afterEach(()=>vi.unstubAllGlobals());
it("renders the profile shell without initiating a server-side settings request",()=>{
  const mock=vi.fn();vi.stubGlobal("fetch",mock);
  const text=renderToStaticMarkup(<ProfileSettings onRefresh={vi.fn()}/>);
  expect(text).toContain("Личные настройки");
  expect(text).not.toContain("Открыть настройки");
  expect(text).not.toContain("Подтвердить");
  expect(mock).not.toHaveBeenCalled();
});
it("sends a request with an idempotency key and no credentials in URL",async()=>{
  const mock=vi.fn().mockResolvedValue(Response.json({pending:true}));
  vi.stubGlobal("fetch",mock);
  await personalApi("deletion-request",new AbortController().signal,{confirm:true},"test");
  expect(mock).toHaveBeenCalledWith(expect.stringMatching(/\/me\/deletion-request$/),expect.objectContaining({
    method:"POST",credentials:"include",redirect:"error",cache:"no-store",
    headers:expect.objectContaining({"Idempotency-Key":"test"})
  }));
});
it("warns before overwriting a changed profile",async()=>{
  vi.stubGlobal("fetch",vi.fn().mockResolvedValue(new Response("",{status:409})));
  await expect(personalApi("preferences",new AbortController().signal,{})).rejects.toThrow("изменилось");
});

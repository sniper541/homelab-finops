import {it,expect,vi,afterEach} from "vitest";
import {renderToStaticMarkup} from "react-dom/server";
vi.mock("./auth",()=>({keycloak:{hasResourceRole:()=>false},getAccessToken:async()=>"synthetic"}));
import ProfileSettings,{personalApi} from "./ProfileSettings";
afterEach(()=>vi.unstubAllGlobals());
it("never loads or submits private settings on mount",()=>{
  const mock=vi.fn();vi.stubGlobal("fetch",mock);
  const text=renderToStaticMarkup(<ProfileSettings onRefresh={vi.fn()}/>);
  expect(text).toContain("Открыть настройки");
  expect(text).not.toContain("Подтвердить");
  expect(mock).not.toHaveBeenCalled();
});
it("sends a request with an idempotency key and no credentials in URL",async()=>{
  const mock=vi.fn().mockResolvedValue(Response.json({pending:true}));
  vi.stubGlobal("fetch",mock);
  await personalApi("deletion-request",new AbortController().signal,{confirm:true},"test");
  expect(mock).toHaveBeenCalledWith(expect.stringMatching(/\/me\/deletion-request$/),expect.objectContaining({
    method:"POST",credentials:"omit",redirect:"error",cache:"no-store",
    headers:expect.objectContaining({"Idempotency-Key":"test"})
  }));
});
it("warns before overwriting a changed profile",async()=>{
  vi.stubGlobal("fetch",vi.fn().mockResolvedValue(new Response("",{status:409})));
  await expect(personalApi("preferences",new AbortController().signal,{})).rejects.toThrow("изменилось");
});

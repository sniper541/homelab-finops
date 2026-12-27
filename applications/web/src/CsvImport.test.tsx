import {afterEach,it,expect,vi} from "vitest";
import {renderToStaticMarkup} from "react-dom/server";
vi.mock("./auth",()=>({getAccessToken:async()=>"synthetic"}));
import CsvImport,{upload,template} from "./CsvImport";
afterEach(()=>vi.unstubAllGlobals());
it("does not offer confirmation before preview",()=>{
 const text=renderToStaticMarkup(<CsvImport onRefresh={vi.fn()}/>);
 expect(text).toContain(template);
 expect(text).not.toContain("Подтвердить импорт");
});
it("sends the source only in the body and needs a receipt for confirmation",async()=>{
 const fetcher=vi.fn().mockImplementation(()=>Promise.resolve(Response.json({})));
 vi.stubGlobal("fetch",fetcher);
 const file={wallet_id:1,csv:"synthetic"};
 const signal=new AbortController().signal;
 await upload(file,signal);await upload(file,signal,"key");
 expect(fetcher.mock.calls[0][0]).toMatch(/csv\/preview$/);
 expect(JSON.parse(fetcher.mock.calls[0][1].body)).toEqual(file);
 expect(fetcher.mock.calls[1][0]).toMatch(/csv\/confirm$/);
 expect(JSON.parse(fetcher.mock.calls[1][1].body)).toEqual({...file,receipt:"key",confirm:true});
});

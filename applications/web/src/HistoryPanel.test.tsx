import { afterEach, expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import type { Transaction } from "./domain";
import { formatCurrency } from "./domain";
vi.mock("./auth", () => ({ getAccessToken: async () => "synthetic" }));
import HistoryPanel, {changeHistory,searchHistory} from "./HistoryPanel";

const row:Transaction={id:1,version:1,amount:101.15,amount_text:"101.15",occurred_at:"2026-04-04T10:00:00Z",
 category:{id:5,name:"Кафе",type:"expense"}};
afterEach(() => vi.unstubAllGlobals());

it("keeps kopecks in dashboard totals",()=>{
 expect(formatCurrency(10.15)).toContain("10,15");
 expect(formatCurrency(-0.01)).toContain("0,01");
});

it("shows exact minor units without destructive actions in overview",()=>{
 const html=renderToStaticMarkup(<HistoryPanel transactions={[row]} refreshing={false} onRefresh={()=>{}}/>);
 expect(html).toContain("101,15 ₽");
 expect(html).toContain("2026");
 expect(html).toContain("Без счёта");
 expect(html).toContain("Корзина");
 expect(html).not.toContain("Подтвердить");
});

it("identifies an entry by wallet and origin",()=>{
 const html=renderToStaticMarkup(<HistoryPanel transactions={[{...row,wallet_id:42,source:"web"}]} refreshing={false} onRefresh={()=>{}}/>);
 expect(html).toContain("Счёт № 42");
 expect(html).toContain("Web");
});

it("keeps search terms out of URLs and requests a look-ahead row",async()=>{
 const fetcher=vi.fn().mockResolvedValue(Response.json([]));
 vi.stubGlobal("fetch",fetcher);
 await searchHistory({search:"секрет",kind:"",offset:8,deleted:true}, new AbortController().signal);
 const [url,opts]=fetcher.mock.calls[0];
 expect(url).toMatch(/transactions\/search$/);
 expect(opts.method).toBe("POST");
 expect(JSON.parse(opts.body)).toEqual({search:"секрет",kind:null,offset:8,deleted:true,limit:9});
});

it("uses versioned POST only, including after restoration", async()=>{
 const fetcher=vi.fn().mockImplementation(async()=>Response.json({}));
 vi.stubGlobal("fetch",fetcher);
 expect(()=>changeHistory({...row,version:undefined},false)).toThrow();
 expect(()=>changeHistory(row,true)).toThrow();
 await changeHistory(row,false);
 await changeHistory({...row,deleted_at:"2026-04-05",version:2},true);
 expect(fetcher.mock.calls[0][0]).toMatch(/1\/trash\?version=1$/);
 expect(fetcher.mock.calls[1][0]).toMatch(/1\/restore\?version=2$/);
 expect(fetcher.mock.calls.every(([,opts])=>opts.method==="POST")).toBe(true);
});

it("surfaces stale versions without automatic retries",async()=>{
 const fetcher=vi.fn().mockResolvedValue(new Response(null,{status:409}));
 vi.stubGlobal("fetch",fetcher);
 await expect(changeHistory(row,false)).rejects.toThrow("изменилась");
 expect(fetcher).toHaveBeenCalledTimes(1);
});

it("renders escaped tags and sends exact match and sorting only in the body",async()=>{
 const html=renderToStaticMarkup(<HistoryPanel transactions={[{...row,tags:["<food>"]}]} refreshing={false} onRefresh={()=>{}}/>);
 expect(html).toContain("#&lt;food&gt;");
 const fetcher=vi.fn().mockResolvedValue(Response.json([]));
 vi.stubGlobal("fetch",fetcher);
 await searchHistory({search:"",kind:"",offset:0,deleted:false,tag:"private",order:"largest"},new AbortController().signal);
 const [url,opts]=fetcher.mock.calls[0];
 expect(url).not.toContain("private");
 expect(JSON.parse(opts.body)).toMatchObject({tag:"private",order:"largest"});
});

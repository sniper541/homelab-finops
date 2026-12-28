import { expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
vi.mock("./auth",()=>({getAccessToken:vi.fn()}));
import { Results, reportPath } from "./PeriodReport";

it("lets the server resolve today in the user zone",()=>{
  expect(reportPath("month","")).toMatch(/period=month$/);
  expect(reportPath("day","2024-02-29")).toMatch(/period=day&on=2024-02-29$/);
});

it("keeps precise totals apart and dates local",()=>{
  const rows=["USD",null].map(currency=>({currency,count:2,income:"9999999999999999.99",expense:"1.01",net:"9999999999999998.98"}));
  const html=renderToStaticMarkup(<Results data={{start:"2024-02-01",end:"2024-02-29",timezone:"Europe/Moscow",totals:rows}}/>);
  expect(html).toContain("01.02.2024 — 29.02.2024");
  expect(html).toContain("Валюта не указана");
  expect(html).toContain("9 999 999 999 999 999,99 USD");
  expect(html).not.toContain("₽");
});

it("does not pass a stale date to all time and passes both range boundaries",()=>{
  expect(reportPath("all","2024-12-01")).toMatch(/period=all$/);
  expect(reportPath("range","2024-02-01","2024-02-29")).toMatch(/period=range&on=2024-02-01&through=2024-02-29$/);
});

it("renders an actual category and no fabricated projection",()=>{
  const row={currency:"RUB",income:"100.00",expense:"25.00",net:"75.00",count:2,
    groups:[{type:"expense" as const,name:"Food",amount:"25.00"}],
    points:[{date:"2024-02-01",income:"100.00",expense:"25.00"}]};
  const html=renderToStaticMarkup(<Results data={{start:null,end:null,timezone:"UTC",totals:[row]}}/>);
  expect(html).toContain("Food");
  expect(html).toContain("75,0%");
  expect(html).not.toContain("Прогноз");
});

import { PrintReport } from "./PeriodReport";
it("prints separate currencies and escapes category names",()=>{
  const totals=["USD","RUB"].map(currency=>({currency,count:1,income:"0",expense:"2",net:"-2",
    groups:[{type:"expense" as const,name:"<script>",amount:"2"}]}));
  const html=renderToStaticMarkup(<PrintReport data={{start:null,end:null,timezone:"UTC",totals}}/>);
  expect(html).toContain("&lt;script&gt;");
  expect(html).toContain("USD");
  expect(html).toContain("RUB");
  expect(html).not.toContain("<button");
});

it("aligns a leap month from Thursday and ranks expenses to the cent",()=>{
  const points=["999999999999999.01","999999999999999.02"].map((expense,i)=>({
    expense,income:"0.00",date:"2024-02-"+(28+i)}));
  const totals=[{currency:"RUB",income:"0",expense:"1999999999999998.03",net:"-1999999999999998.03",
    count:2,step:"day" as const,points}];
  const html=renderToStaticMarkup(<Results data={{start:"2024-02-01",end:"2024-02-29",timezone:"UTC",totals}}/>);
  expect(html.match(/data-level=/g)).toHaveLength(29);
  expect(html).toContain("grid-column:4");
  expect(html).toContain("01.02.2024 · 0,00 RUB");
  expect(html.split("Самые затратные дни")[1].split("</span>")[0]).toContain("29.02.2024");
});

import {reportRequest} from "./ReportFilters";
it("keeps all filtered report criteria out of URLs including downloads",()=>{
  const criteria={tag:"Private",wallet_id:17,category_id:20,currency:"RUB",kind:"income"};
  for(const fmt of ["json","csv","xlsx"] as const){
    const req=reportRequest(reportPath("month",""),fmt,"mock",criteria);
    expect(req.path).toMatch(new RegExp("/reports/filtered/"+fmt+"[?]period=month$"));
    expect(req.options.method).toBe("POST");
    expect(req.options.body).toBe(JSON.stringify(criteria));
  }
});

it("shows a negative wallet balance even without income or expense rows",()=>{
  const data={start:null,end:null,timezone:"UTC",totals:[],balances:[{currency:"EUR",step:"month" as const,
    opening:"0",closing:"-20.1500",points:[{date:"2024-02-01",value:"-20.1500"}]}]};
  for(const view of [<Results data={data}/>,<PrintReport data={data}/>]){
    const html=renderToStaticMarkup(view);
    expect(html).toContain("-20,15 EUR");
    expect(html).toContain("2024-02");
  }
});

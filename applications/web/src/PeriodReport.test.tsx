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

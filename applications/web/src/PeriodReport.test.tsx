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

import {expect,it,vi} from "vitest";
import {renderToStaticMarkup} from "react-dom/server";
vi.mock("./auth",()=>({getAccessToken:vi.fn()}));
import Planning,{planBody,Progress} from "./Planning";
const plans={month:"2026-03-01",timezone:"UTC",threshold:90,goals:[],rules:[],
  budgets:[{category_id:null,id:1,name:null,amount:"10",spent:"0",remaining:"10",state:"ok" as const,version:4}]};
it("uses the current budget version and exact amounts",()=>{
  const data=new FormData();data.set("amount","123,45");
  expect(planBody("budgets",data,plans)).toEqual({month:plans.month,amount:"123.45",category_id:null,version:4});
  data.set("category","2");expect(planBody("budgets",data,plans)).toHaveProperty("version",null);
  data.set("amount","0");expect(()=>planBody("budgets",data,plans)).toThrow();
});
it("never confirms a recurring entry by default",()=>{
  const html=renderToStaticMarkup(<Planning categories={[]} refresh={{}} onRefresh={vi.fn()}/>);
  expect(html).not.toContain("Подтвердить");
  expect(renderToStaticMarkup(<Progress value="-5" target="10"/>)).toContain('value="0"');
  expect(renderToStaticMarkup(<Progress value="11" target="10"/>)).toContain('value="100"');
});

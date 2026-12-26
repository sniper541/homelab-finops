import { expect, it, vi } from "vitest";
import { renderToStaticMarkup } from "react-dom/server";
import NewEntry, { entryPayload } from "./NewEntry";

function fields(amount:string){
  const form=new FormData();
  for(const [k,v] of Object.entries({amount,type:"expense",wallet:"3",name:" Food ",when:"2025-02-01T10:15"})) form.set(k,v);
  return form;
}

it("keeps kopecks, local time and mutually exclusive category options",()=>{
  const data=fields("999999999999,99");
  expect(entryPayload(data)).toEqual({amount:"999999999999.99",wallet_id:3,type:"expense",
    new_category:"Food",description:null,occurred_at:new Date(2025,1,1,10,15).toISOString()});
  data.set("category","2");
  expect(entryPayload(data)).toHaveProperty("category_id",2);
  expect(entryPayload(data)).not.toHaveProperty("new_category");
});

it.each(["0","0,00","-1","1.123","2e4","1000000000000"])("rejects %s",amount=>{
  expect(()=>entryPayload(fields(amount))).toThrow();
});

it("excludes archived and non-RUB wallets",()=>{
  const accounts=[{id:1,currency:"USD",archived:false,name:"Foreign"},{id:2,currency:"RUB",archived:true,name:"Archived"}];
  const html=renderToStaticMarkup(<NewEntry accounts={accounts} categories={[]} loading={false}
    send={vi.fn()} onSaved={vi.fn()}/>);
  expect(html).not.toMatch(/Foreign|Archived|Добавить операцию/);
});

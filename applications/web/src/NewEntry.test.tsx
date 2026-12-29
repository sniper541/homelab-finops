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

it("includes active foreign-currency wallets and excludes archived wallets",()=>{
  const accounts=[{id:1,currency:"USD",archived:false,name:"Foreign"},{id:2,currency:"RUB",archived:true,name:"Archived"}];
  const html=renderToStaticMarkup(<NewEntry accounts={accounts} categories={[]} loading={false}
    send={vi.fn()} onSaved={vi.fn()}/>);
  expect(html).toContain("Добавить операцию");
  expect(html).toContain("Foreign");
  expect(html).not.toContain("Archived");
});

it("preserves the original timestamp and version only for an edit",()=>{
  const data=fields("10,50");
  const item={id:1,version:4,occurred_at:new Date(2025,1,1,10,15,37).toISOString(),
    category:{id:4,type:"expense" as const,name:"Food"},amount:9};
  expect(entryPayload(data,{item,mode:"edit"})).toMatchObject({version:4,occurred_at:item.occurred_at});
  expect(entryPayload(data,{item,mode:"copy"})).not.toHaveProperty("version");
  expect(()=>entryPayload(data,{item:{...item,deleted_at:"2025"},mode:"edit"})).toThrow();
});

it("normalizes tags and allows explicit removal",()=>{
  const data=fields("1");
  data.set("tags"," Работа , Семья ");
  expect(entryPayload(data).tags).toEqual(["Работа","Семья"]);
  data.set("tags","a,A");
  expect(()=>entryPayload(data)).toThrow();
  data.set("tags","");
  expect(entryPayload(data).tags).toEqual([]);
});

import { expect,it,vi } from "vitest";
import {renderToStaticMarkup} from "react-dom/server";
vi.mock("./auth",()=>({getAccessToken:vi.fn()}));
import CategoryLibrary,{categoryBody} from "./CategoryLibrary";

it("requires a user action for defaults and does not render active content in a name",()=>{
  const text=renderToStaticMarkup(<CategoryLibrary items={[{id:2,type:"expense",name:"<script>"}]} onRefresh={vi.fn()}/>);
  expect(text).toContain("&lt;script&gt;");
  expect(text).toContain("Убрать из списка");
  expect(text).not.toContain("Прошлые операции сохранятся.");
});
it("only submits category fields and keeps the original version",()=>{
  const data=new FormData();
  data.set("name"," Одежда "); data.set("parent","4"); data.set("order","-3"); data.set("user_id","5");
  expect(categoryBody(data,{id:7,type:"income",name:"Old",version:"saved"})).toEqual({
    name:"Одежда",parent_id:4,sort_order:-3,version:"saved",icon:null,color:null});
  data.set("parent","-3");
  expect(()=>categoryBody(data)).toThrow();
});

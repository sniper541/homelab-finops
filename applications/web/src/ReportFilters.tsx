import { bearerHeader } from "./nativeAuth";
import {  } from "./nativeAuth";
import { useState } from "react";
import type { Category } from "./domain";
import { ledgerRequest } from "./Wallets";

export type Criteria = {
  wallet_id?:number; category_id?:number; currency?:string; kind?:string; tag?:string;
};
type Account = {id:number; name:string; currency:string};
export type Applied = {criteria:Criteria; summary:string};

export function reportRequest(url:string,format:"json"|"csv"|"xlsx",token:string,criteria?:Criteria) {
  const headers={...bearerHeader(token)};
  if(criteria) return {
    path:url.replace("/reports/period?","/reports/filtered/"+format+"?"),
    options:{method:"POST",headers:{...headers,"Content-Type":"application/json"},body:JSON.stringify(criteria)}
  };
  return {path:format==="json"?url+"&details=true":url.replace("/reports/period?","/reports/export/"+format+"?"),
    options:{method:"GET",headers}};
}

export function ReportFilters({categories,apply,current}:{categories:Category[];apply:(value?:Applied)=>void;current?:Applied}) {
  const [accounts,setAccounts]=useState<Account[]>();
  const [failed,fail]=useState(false);
  const [busy,loading]=useState(false);
  async function load() {
    if(busy)return;
    loading(true);fail(false);
    try {
      const result:Account[]=[];
      for(const archived of [false,true]) {
        let after=0;
        for(;;) {
          const page:Account[]=await ledgerRequest("/wallets?archived="+archived+"&limit=200&after="+after);
          result.push(...page);
          if(page.length<200)break;
          if(page[page.length-1].id<=after)throw Error();
          after=page[page.length-1].id;
        }
      }
      setAccounts(result);
    } catch { fail(true) } finally { loading(false) }
  }
  return <details className="report-filters" onToggle={e=>{if(e.currentTarget.open)load()}}>
    <summary>{current?"Фильтры · "+current.summary:"Фильтры отчёта"}</summary>
    <form onSubmit={e=>{
      e.preventDefault();
      const f=new FormData(e.currentTarget);
      const criteria:Criteria={};
      const titles:string[]=[];
      for(const key of ["wallet_id","category_id","kind","currency"] as const) {
        const value=f.get(key);
        if(!value)continue;
        if(key==="wallet_id"||key==="category_id")criteria[key]=Number(value);
        else criteria[key]=String(value);
        titles.push((e.currentTarget.elements.namedItem(key) as HTMLSelectElement).selectedOptions[0].text);
      }
      const tag=String(f.get("tag")??"").trim();
      if(tag){criteria.tag=tag;titles.push("#"+tag)}
      apply(titles.length?{criteria,summary:titles.join(" · ")}:undefined);
    }}>
      <label>Счёт<select name="wallet_id" disabled={busy||failed}>
        <option value="">{busy?"Загрузка…":"Все счета"}</option>
        {accounts?.map(a=><option key={a.id} value={a.id}>{a.name} · {a.currency}</option>)}
      </select></label>
      <label>Категория<select name="category_id">
        <option value="">Все категории</option>
        {categories.map(c=><option key={c.id} value={c.id}>
          {c.parent_id?(categories.find(a=>a.id===c.parent_id)?.name??"Подкатегория")+" / ":""}
          {c.name} · {c.type==="income"?"доход":"расход"}
        </option>)}
      </select></label>
      <label>Тип<select name="kind"><option value="">Все типы</option><option value="expense">Расходы</option>
        <option value="income">Доходы</option></select></label>
      <label>Валюта<select name="currency"><option value="">Все валюты</option>
        {["RUB","EUR","USD"].map(c=><option key={c}>{c}</option>)}
        <option value="legacy">Без валюты</option></select></label>
      <label>Точный тег<input name="tag" autoComplete="off" maxLength={64} placeholder="Например, отпуск"/></label>
      <button className="ghost-button" disabled={busy||failed}>Применить</button>
      <button className="ghost-button" type="reset" onClick={()=>apply()}>Сбросить</button>
      {failed && <button className="ghost-button" type="button" onClick={load}>Загрузить счета заново</button>}
    </form>
    <small>Категория учитывает только свои операции. Подкатегории выбираются отдельно.</small>
  </details>;
}

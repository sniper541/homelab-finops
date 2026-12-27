import { useState, useEffect } from "react";
import { CalendarDays } from "lucide-react";
import { getAccessToken } from "./auth";
import { moneyText } from "./Wallets";
import "./period.css";

const periods = { day:"День", week:"Неделя", month:"Месяц", year:"Год" };
type Period = keyof typeof periods;
type Total = { currency:string|null; count:number; income:string; expense:string; net:string };
type Report = { start:string; end:string; timezone:string; totals:Total[] };

export function reportPath(period:Period, date:string) {
  const params=new URLSearchParams({period});
  if(date) params.set("on",date);
  return (import.meta.env.VITE_API_BASE_URL ?? "/api")+"/reports/period?"+params;
}

const day=(date:string)=>date.split("-").reverse().join(".");

export function Results({data}:{data:Report}) {
  return <>
    <p>{day(data.start)}{data.start!==data.end && " — "+day(data.end)} · {data.timezone}</p>
    {!data.totals.length && <p>За этот период операций нет.</p>}
    {data.totals.map(row=><div key={row.currency??"legacy"} className="period-row">
      <div><small>Операций · {row.count}</small><strong>{row.currency??"Валюта не указана"}</strong></div>
      {(["income","expense","net"] as const).map((field,index)=>
        <div key={field}><small>{["Доходы","Расходы","Разница"][index]}</small>
          <strong className={field}>{moneyText(row[field],row.currency??"").trim()}</strong></div>)}
    </div>)}
  </>;
}

export default function PeriodReport({refresh}:{refresh:object}) {
  const [period,choose]=useState<Period>("month");
  const [on,setOn]=useState("");
  const [attempt,retry]=useState(0);
  const [data,setData]=useState<Report>();
  const [failed,setFailed]=useState(false);
  useEffect(()=>{
    const controller=new AbortController();
    const {signal}=controller;
    setFailed(false);
    setData(undefined);
    async function read() {
      const token=await getAccessToken();
      const response=await fetch(reportPath(period,on),{signal,cache:"no-store",redirect:"error",
        headers:{Authorization:"Bearer "+token}});
      if(!response.ok) throw new Error();
      const report=await response.json();
      if(!signal.aborted)setData(report);
    }
    read().catch(()=>{if(!signal.aborted)setFailed(true)});
    return ()=>controller.abort();
  },[period,on,attempt,refresh]);
  return <section className="period-report" id="reports" aria-labelledby="period-heading">
    <div className="period-toolbar">
      <h2 id="period-heading"><CalendarDays aria-hidden="true"/>Отчёт за период</h2>
      <div className="period-tabs" role="group" aria-label="Интервал отчёта">
        {(Object.keys(periods) as Period[]).map(k=><button type="button" key={k}
          aria-pressed={period===k} onClick={()=>choose(k)}>{periods[k]}</button>)}
      </div>
      <label>Дата внутри периода<input type="date" min="1900-01-01" max="9998-12-31"
        value={on} onChange={e=>setOn(e.currentTarget.value)}/></label>
      {on && <button className="ghost-button" onClick={()=>setOn("")}>Сегодня</button>}
    </div>
    <div aria-live="polite">
      {failed?<p role="alert">Не удалось загрузить отчёт. <button className="ghost-button"
        onClick={()=>retry(i=>i+1)}>Повторить</button></p>:data?<Results data={data}/>:<p>Загружаем отчёт…</p>}
    </div>
    <small>Все операции за период, кроме переводов и записей в корзине. Валюты учитываются отдельно.</small>
  </section>
}

import { browserCredentials } from "./nativeAuth";
import {ReportFilters,reportRequest,type Applied,type Criteria} from "./ReportFilters";
import type { Category } from "./domain";
import { useState, useEffect, useRef } from "react";
import { CalendarDays, ChartNoAxesCombined, ChevronLeft, ChevronRight } from "lucide-react";
import { getAccessToken } from "./auth";
import { moneyText } from "./Wallets";
import "./period.css";

const periods = { day:"День", week:"Неделя", month:"Месяц", quarter:"Квартал", half:"Полугодие", year:"Год", all:"Всё время", range:"Свои даты" };
type Period = keyof typeof periods;
type Point = {date:string; income:string; expense:string};
type Total = {
  currency:string|null; count:number; income:string; expense:string; net:string;
  previous?:{start:string;end:string;expense:string;change:string}|null;
  monthly?:string|null;largest?:string;daily?:string|null; forecast?:string|null; largest_expense?:string;
  groups?:{id?:number;name:string;type:"income"|"expense";amount:string}[];
  points?:Point[];step?:"month"|"day"|"year";
};
type Balance = {currency:string;step:"year"|"month"|"day";opening:string;closing:string;points:{date:string;value:string}[]};

function BalanceLine({series}:{series:Balance}) {
  const [picked,pick]=useState<number>();
  const money=(n:string)=>moneyText(n,series.currency);
  const values=series.points.map(p=>Number(p.value));
  const lo=Math.min(0,...values),hi=Math.max(0,...values);
  const height=(v:number)=>100*(v-lo)/(hi-lo||1);
  const selected=series.points[picked??values.length-1];
  const label=(d:string)=>d.slice(0,series.step==="year"?4:series.step==="month"?7:10);
  return <section className="balance-track">
    <h3>Остаток на активных счетах · {series.currency}</h3>
    <p>До периода {money(series.opening)} · На конец периода <b>{money(series.closing)}</b></p>
    {selected && <>
      <div role="group" aria-label="Остаток на конец интервала">
        {series.points.map((p,i)=><button type="button" key={p.date} onClick={()=>pick(i)} onFocus={()=>pick(i)}
          onMouseEnter={()=>pick(i)} aria-pressed={p===selected} aria-label={label(p.date)+" · "+money(p.value)}>
          <i style={{bottom:Math.min(height(0),height(values[i]))+"%",height:Math.abs(height(values[i])-height(0))+"%",
            background:values[i]<0?"#ffb589":"#88d9bf"}}/>
        </button>)}
      </div>
      <p aria-live="polite">{label(selected.date)} · {money(selected.value)}</p>
    </>}
    <small>С учётом переводов. До 36 последних интервалов с движениями или открытием счёта. Начальная сумма учитывается с открытия или более ранней первой операции.</small>
  </section>;
}

type Report = {balances?:Balance[];summary?:string;start:string|null; end:string|null; timezone:string; totals:Total[]};

export function reportPath(period:Period, date:string, through="") {
  const params=new URLSearchParams({period});
  if(date && period!=="all") params.set("on",date);
  if(period==="range" && through) params.set("through",through);
  return (import.meta.env.VITE_API_BASE_URL ?? "/api")+"/reports/period?"+params;
}

const day=(date:string)=>date.split("-").reverse().join(".");

export type Selection = {wallet_id?:number;tag?:string;category_id:number; name:string; kind:string; currency:string; start?:string; end?:string};
type Drill = (choice:Selection)=>void;
function SpendingCalendar({row,start,end}:{row:Total;start:string;end:string}) {
  const [picked,select]=useState<string>();
  // The API already returns civil dates in the profile's zone. UTC avoids a second conversion.
  const dates=[];
  for(let t=Date.parse(start);t<=Date.parse(end) && dates.length<31;t+=86400000)
    dates.push(new Date(t).toISOString().slice(0,10));
  const offset=(new Date(start).getUTCDay()+6)%7;
  const spending=new Map(row.points?.map(p=>[p.date,p.expense]));
  const amount=(d:string)=>spending.get(d)??"0.00";
  const cents=(d:string)=>BigInt(amount(d).split(".")[0])*100n+BigInt((amount(d).split(".")[1]??"").padEnd(2,"0"));
  const top=dates.filter(d=>cents(d)>0n).sort((a,b)=>cents(a)===cents(b)?0:cents(a)>cents(b)?-1:1).slice(0,3);
  const max=Number(amount(top[0]))||1;
  const active=picked??top[0]??start;
  const money=(d:string)=>moneyText(amount(d),row.currency??"");
  return <div className="calendar-board">
    <div>
      <h3>Календарь расходов</h3>
      <div className="spend-days" role="group" aria-label="Расходы по дням">
        {["Пн","Вт","Ср","Чт","Пт","Сб","Вс"].map(n=><span key={n}>{n}</span>)}
        {dates.map((d,i)=><button type="button" key={d} style={{gridColumn:i===0?offset+1:undefined}}
          data-level={Math.ceil(4*Number(amount(d))/max)} aria-pressed={d===active}
          aria-label={day(d)+" · "+money(d)} onClick={()=>select(d)} onFocus={()=>select(d)}>
          {Number(d.slice(-2))}
        </button>)}
      </div>
      <p aria-live="polite">{day(active)} · <b>{money(active)}</b></p>
      <small>Чем ярче день, тем больше расходы. Выберите день, чтобы увидеть сумму.</small>
    </div>
    <div>
      <h3>Самые затратные дни</h3>
      {top.length===0 && <p>Расходов нет.</p>}
      {top.map(d=><button type="button" key={d} onClick={()=>select(d)} aria-pressed={d===active}>
        <span>{day(d)}</span><b>{money(d)}</b></button>)}
    </div>
  </div>;
}

function Insights({row,data,open}:{row:Total;data:Report;open?:Drill}) {
  const [kind,setKind]=useState<"income"|"expense">("expense");
  const [chosen,pick]=useState<number>();
  const money=(n:string)=>moneyText(n,row.currency??"").trim();
  const groups=(row.groups??[]).filter(g=>g.type===kind);
  const [offset,slide]=useState(0);
  const [size,resize]=useState(8);
  useEffect(()=>{
    const mq=window.matchMedia("(min-width: 1200px)");
    const change=()=>{ resize(mq.matches?14:8);slide(0);pick(undefined); };
    change();
    mq.addEventListener("change",change);
    return ()=>mq.removeEventListener("change",change);
  },[]);
  const series=row.points??[];
  const stop=series.length-offset;
  const points=series.slice(Math.max(0,stop-size),stop);
  const shift=(by:number)=>{slide(offset+by);pick(undefined)};
  const peak=Math.max(1,...points.flatMap(p=>[Number(p.income),Number(p.expense)]));
  const active=points[chosen??points.length-1];
  const label=(p:Point)=>row.step==="year"?p.date.slice(0,4):row.step==="month"?day(p.date).slice(3):day(p.date);
  const previous=row.previous;
  return <>
    <div className="period-row">
      <div><small>Операций · {row.count}</small><strong>{row.currency??"Валюта не указана"}</strong></div>
      {(["income","expense","net"] as const).map((field,index)=>
        <div key={field}><small>{["Доходы","Расходы","Чистый поток"][index]}</small>
          <strong className={field}>{money(row[field])}</strong></div>)}
    </div>
    {previous && <p className="compare-line">Расходы за {day(previous.start)} — {day(previous.end)} · {money(previous.expense)}
      <b>Изменение {Number(previous.change)>0?"+":""}{money(previous.change)}</b></p>}
    {!!row.count && <div className="insight-board">
      <div>
        <h3>Денежный поток</h3>
        {active && <>
          <p aria-live="polite">{label(active)} · <span className="flow-in">Доходы {money(active.income)}</span> · <span className="flow-out">Расходы {money(active.expense)}</span></p>
          <div className="flow-track" role="group" aria-label="Динамика по активным интервалам">
            {points.map((p,i)=><button type="button" key={p.date} onFocus={()=>pick(i)} onClick={()=>pick(i)}
              onMouseEnter={()=>pick(i)} aria-pressed={p===active}
              aria-label={label(p)+". Доходы "+money(p.income)+", расходы "+money(p.expense)}>
              <i style={{height:Number(p.income)/peak*100+"%"}}/>
              <i style={{height:Number(p.expense)/peak*100+"%"}}/>
            </button>)}
          </div>
          <div className="flow-labels">
            <button type="button" disabled={stop<=size} onClick={()=>shift(size)} aria-label="Раньше"><ChevronLeft size={16}/></button>
            <small>{label(points[0])}{points.length>1 && " — "+label(points[points.length-1])}</small>
            <button type="button" disabled={!offset} onClick={()=>shift(-size)} aria-label="Позже"><ChevronRight size={16}/></button>
          </div>
          <small>До 36 последних интервалов с операциями. Выберите столбец для просмотра.</small>
        </>}
      </div>
      <div>
        <h3>Ведущие категории</h3>
        <div className="period-tabs" role="group" aria-label="Тип категорий">
          {(["expense","income"] as const).map(k=><button type="button" key={k} aria-pressed={kind===k}
            onClick={()=>setKind(k)}>{k==="income"?"Доходы":"Расходы"}</button>)}
        </div>
        {!groups.length && <p>Нет операций этого типа.</p>}
        {groups.map(g=><div key={g.name} className="flow-category">
          <div>{g.id && open ? <button type="button" className="category-link" onClick={()=>open({
            category_id:g.id!,kind:g.type,name:g.name,currency:row.currency??"legacy",
            start:data.start??undefined,end:data.end??undefined
          })}>{g.name}</button>:<span>{g.name}</span>}<b>{money(g.amount)}</b></div>
          <meter aria-label={g.name} min="0" max={Number(row[kind])||1} value={Number(g.amount)}/>
        </div>)}
      </div>
      <dl>
        {row.monthly!=null && <div><dt>В среднем за календарный месяц</dt><dd>{money(row.monthly)}</dd></div>}
        {row.largest!=null && <div><dt>Крупнейшая операция</dt><dd>{money(row.largest)}</dd></div>}
        {row.daily!=null && <div><dt>В среднем в день</dt><dd>{money(row.daily)}</dd></div>}
        {row.largest_expense!=null && <div><dt>Крупнейший расход</dt><dd>{money(row.largest_expense)}</dd></div>}
        {Number(row.income)>0 && <div><dt>Доля накоплений</dt><dd>{(100*Number(row.net)/Number(row.income)).toFixed(1).replace(".",",")}%</dd></div>}
        {row.forecast!=null && <div><dt>Прогноз расходов за месяц</dt><dd>{money(row.forecast)}</dd></div>}
      </dl>
    </div>}
    {row.step==="day" && data.start && data.end && data.start!==data.end &&
      <SpendingCalendar key={data.start+data.end} row={row} start={data.start} end={data.end}/>}
  </>;
}

export function Results({data,open}:{data:Report;open?:Drill}) {
  return <>
    <p>{data.start?day(data.start):"Всё время"}{data.end && data.start!==data.end && " — "+day(data.end)} · {data.timezone}</p>
    {!data.totals.length && <p>За этот период операций нет.</p>}
    {data.balances?.map(s=><BalanceLine key={s.currency} series={s}/>)}
    {data.totals.map(row=><Insights key={row.currency??"legacy"} row={row} data={data} open={open}/>)}
  </>;
}

export function PrintReport({data}:{data:Report}) {
  return <article className="print-report">
    <h1>FinOps · Отчёт о движении денег</h1>
    <p>{data.start?day(data.start):"Всё время"}{data.end && " — "+day(data.end)} · {data.timezone}</p>
    {data.summary && <p>Фильтры · {data.summary}</p>}
    <p>Доходы и расходы без переводов и удалённых операций. До пяти категорий каждого типа и 36 последних активных интервалов.</p>
    {!data.totals.length && <p>За этот период операций нет.</p>}
    {data.totals.map(r=><section key={r.currency??"legacy"}>
      <h2>{r.currency??"Без валюты"} · Операций {r.count}</h2>
      <table><tbody>
        {([["Доходы",r.income],["Расходы",r.expense],["Чистый поток",r.net],
          ["В среднем за день",r.daily],["Крупнейший расход",r.largest_expense],
          ["В среднем за месяц",r.monthly],["Крупнейшая операция",r.largest],
          ["Прогноз расходов",r.forecast],["Изменение расходов",r.previous?.change]]).map(([label,n])=>
            n!=null && <tr key={label}><th>{label}</th><td>{moneyText(n,"")}</td></tr>)}
        {r.previous && <tr><th>Расходы за {day(r.previous.start)} — {day(r.previous.end)}</th>
          <td>{moneyText(r.previous.expense,"")}</td></tr>}
        {r.groups?.map(g=><tr key={g.type+g.name}><td>{g.type==="income"?"Доходы":"Расходы"} · {g.name}</td>
          <td>{moneyText(g.amount,"")}</td></tr>)}
      </tbody></table>
      {!!r.points?.length && <table><thead><tr><th>Интервал</th><th>Доходы</th><th>Расходы</th></tr></thead>
        <tbody>{r.points.map(p=><tr key={p.date}><td>{p.date.slice(0,r.step==="year"?4:r.step==="month"?7:10)}</td>
          <td>{moneyText(p.income,"")}</td><td>{moneyText(p.expense,"")}</td></tr>)}</tbody></table>}
    </section>)}
    {data.balances?.map(s=><section key={s.currency}>
      <h2>Остатки с переводами · {s.currency}</h2>
      <table><tbody><tr><th>До периода</th><td>{moneyText(s.opening,s.currency)}</td></tr>
        {s.points.map(p=><tr key={p.date}><td>{p.date.slice(0,s.step==="year"?4:s.step==="month"?7:10)}</td>
          <td>{moneyText(p.value,s.currency)}</td></tr>)}
        <tr><th>На конец периода</th><td>{moneyText(s.closing,s.currency)}</td></tr>
      </tbody></table>
    </section>)}
  </article>;
}

function Exports({url,criteria}:{url:string;criteria?:Criteria}) {
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState(false);
  const active=useRef<AbortController|null>(null);
  useEffect(()=>()=>active.current?.abort(),[]);
  async function save(format:"csv"|"xlsx") {
    if(active.current) return;
    const controller=new AbortController();
    active.current=controller;
    setBusy(true);
    setError(false);
    try {
      const token=await getAccessToken();
      const {path,options}=reportRequest(url,format,token,criteria);
      const response=await fetch(path,{...options,
        signal:controller.signal,cache:"no-store",credentials:browserCredentials(),redirect:"error"});
      const mime=format==="csv"?"text/csv":"application/vnd.openxmlformats-officedocument.spreadsheetml.sheet";
      if(!response.ok || response.headers.get("content-type")?.split(";")[0]!==mime) throw new Error();
      const blob=await response.blob();
      if(controller.signal.aborted) return;
      const link=document.createElement("a");
      link.href=URL.createObjectURL(blob);
      link.download="finops-report."+format;
      setTimeout(()=>URL.revokeObjectURL(link.href),30000);
      link.click();
    } catch {
      if(!controller.signal.aborted) setError(true);
    } finally {
      active.current=null;
      if(!controller.signal.aborted) setBusy(false);
    }
  }
  return <div className="report-actions">
    <strong>Сохранить отчёт</strong>
    {(["csv","xlsx"] as const).map(f=><button type="button" className="ghost-button" key={f}
      disabled={busy} onClick={()=>save(f)}>{f.toUpperCase()}</button>)}
    <button type="button" className="ghost-button" onClick={()=>window.print()}>Печать / PDF</button>
    {busy && <span role="status">Готовим файл…</span>}
    {error && <span role="alert">Не удалось скачать отчёт. Повторите попытку.</span>}
  </div>;
}

export default function PeriodReport({refresh,open,categories=[]}:{refresh:object;open?:Drill;categories?:Category[]}) {
  const [filters,apply]=useState<Applied>();
  const [period,choose]=useState<Period>("month");
  const [on,setOn]=useState("");
  const [through,setThrough]=useState("");
  const [attempt,retry]=useState(0);
  const [data,setData]=useState<Report>();
  const [failed,setFailed]=useState(false);
  const invalid=period==="range" && (!on||!through||on>through);
  useEffect(()=>{
    const controller=new AbortController();
    const {signal}=controller;
    setFailed(false);
    setData(undefined);
    if(invalid) return;
    async function read() {
      const token=await getAccessToken();
      const {path,options}=reportRequest(reportPath(period,on,through),"json",token,filters?.criteria);
      const response=await fetch(path,{...options,signal,cache:"no-store",redirect:"error",credentials:browserCredentials()});
      if(!response.ok) throw new Error();
      const report=await response.json();
      if(!signal.aborted)setData({...report,summary:filters?.summary});
    }
    read().catch(()=>{if(!signal.aborted)setFailed(true)});
    return ()=>controller.abort();
  },[period,on,through,attempt,refresh,invalid,filters]);
  return <section className="period-report" id="reports" aria-labelledby="period-heading">
    <div className="period-toolbar">
      <h2 id="period-heading"><ChartNoAxesCombined aria-hidden="true"/>Аналитика</h2>
      <div className="period-tabs" role="group" aria-label="Интервал отчёта">
        {(Object.keys(periods) as Period[]).map(k=><button type="button" key={k}
          aria-pressed={period===k} onClick={()=>choose(k)}>{periods[k]}</button>)}
      </div>
      {period!=="all" && <label><CalendarDays size={16}/>{period==="range"?"С":"Дата внутри периода"}<input type="date" min="1900-01-01" max="9998-12-31"
        value={on} onChange={e=>setOn(e.currentTarget.value)}/></label>}
      {period==="range" && <label>По<input type="date" min={on||"1900-01-01"} max="9998-12-31"
        value={through} onChange={e=>setThrough(e.currentTarget.value)}/></label>}
      {on && period!=="range" && period!=="all" && <button className="ghost-button" onClick={()=>setOn("")}>Сегодня</button>}
    </div>
    <ReportFilters current={filters} categories={categories} apply={value=>{setData(undefined);apply(value);retry(n=>n+1)}}/>
    <div aria-live="polite">
      {invalid?<p>Укажите начало и конец периода по порядку.</p>:failed?<p role="alert">Не удалось загрузить отчёт. <button className="ghost-button"
        onClick={()=>retry(i=>i+1)}>Повторить</button></p>:data?<Results data={data} open={open?choice=>open({...choice,
          wallet_id:filters?.criteria.wallet_id,tag:filters?.criteria.tag}):undefined}/>:<p>Загружаем отчёт…</p>}
    </div>
    <small>Доходы и расходы без переводов и корзины. Валюты разделены. Средние учитывают календарные дни и месяцы до сегодня включительно, в том числе неполные. Прогноз по текущему темпу расходов.</small>
    {data && !invalid && <>
      <Exports criteria={filters?.criteria} key={reportPath(period,on,through)} url={reportPath(period,data.start??"",data.end??"")}/>
      <PrintReport data={data}/>
    </>}
  </section>
}

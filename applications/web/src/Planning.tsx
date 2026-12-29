import {useEffect,useRef,useState} from "react";
import {currencies,type Category} from "./domain";
import {ledgerRequest,moneyText} from "./Wallets";
import "./planning.css";

const cycle={day:"День",week:"Неделя",month:"Месяц",year:"Год"};
type Budget={id:number;currency?:string;category_id:number|null;name:string|null;amount:string;spent:string;remaining:string;state:"ok"|"near"|"over";version:number};
type Goal={id:number;currency?:string;name:string;wallet:string;balance:string;target:string;version:number;due_date:string|null};
type Rule={id:number;currency?:string;type:string;name:string;wallet:string;amount:string;cadence:keyof typeof cycle;
  next_due:string;local_zone:string;due:boolean;available:boolean;wallet_id:number;category_id:number;
  interval_count:number;version:number;enabled:boolean;remind_days:number|null};
type CalendarEntry={rule_id:number;due:string;name:string;type:string;currency:string;amount:string};
type Forecast={period:"month"|"year";currency:string;type:string;amount:string};
type Paid={currency:string;type:string;month:string;year:string};
type Plans={month:string;timezone:string;threshold:number;budgets:Budget[];goals:Goal[];rules:Rule[];calendar?:CalendarEntry[];forecast?:Forecast[];paid?:Paid[]};
type Mode="budgets"|"goals"|"rules";
type Account={id:number;name:string;currency:string};
const money=(s:string,currency="RUB")=>moneyText(s,currency);
const date=(s:string)=>s.split("-").reverse().join(".");
const title={budgets:"Лимит расходов", goals:"Цель", rules:"Новая подписка"};

export function planBody(mode:Mode,form:FormData,plans:Plans) {
  const field=(k:string)=>String(form.get(k)??"").trim();
  const amount=field("amount").replace(",",".");
  if(!/^\d{1,12}(\.\d{1,2})?$/.test(amount)||!/[1-9]/.test(amount))throw new Error("Проверьте сумму.");
  const category_id=Number(field("category"))||null;
  const currency=field("currency");
  if(mode==="budgets")return {amount,month:plans.month,category_id,...(currency?{currency}:{}),
    version:plans.budgets.find(b=>b.category_id===category_id && (b.currency??"RUB")===(currency||"RUB"))?.version??null};
  const wallet_id=Number(field("wallet"));
  if(!wallet_id)throw new Error("Выберите счёт.");
  if(mode==="goals")return {target:amount,wallet_id,name:field("name"),due_date:field("date")||null};
  return {amount,wallet_id,category_id,cadence:field("cadence"),first_due:field("date"),
    name:field("name")||null,interval_count:Number(field("interval")||1),
    remind_days:field("reminder")===""?null:Number(field("reminder"))};
}

export function Progress({value,target}:{value:string;target:string}) {
  const percent=Math.max(0,Math.min(100,Number(value)/Number(target)*100));
  return <progress aria-label="Прогресс" max={100} value={percent}/>;
}

export default function Planning({categories,refresh,onRefresh}:{categories:Category[];refresh:object;onRefresh:()=>void}) {
  const [month,selectMonth]=useState("");
  const [plans,setPlans]=useState<Plans>();
  const [accounts,setAccounts]=useState<Account[]>([]);
  const [mode,setMode]=useState<Mode>();
  const [editing,setEditing]=useState<Rule>();
  const [action,setAction]=useState<{path:string;label:string;body?:object}>();
  const [busy,setBusy]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const [reload,retry]=useState(0);
  const request=useRef({key:"",fingerprint:""});
  const pending=useRef(false);
  useEffect(()=>{
    let live=true;
    setError("");setPlans(undefined);setMode(undefined);setEditing(undefined);setAction(undefined);
    async function read(){
      const data:Plans=await ledgerRequest("/plans?subscriptions=true"+(month?"&month="+month+"-01":""));
      const wallets:Account[]=[];
      while(live){
        const page=await ledgerRequest("/wallets?limit=200&after="+(wallets.at(-1)?.id??0));
        wallets.push(...page);
        if(page.length<200)break;
      }
      if(live){setPlans(data);setAccounts(wallets);}
    }
    read().catch(()=>{if(live)setError("Не удалось загрузить планы.");});
    return ()=>{live=false;};
  },[month,refresh,reload]);
  async function save(path:string,payload?:object){
    if(pending.current)return;
    pending.current=true;setBusy(true);setError("");setNotice("");
    try{
      const body=JSON.stringify(payload??{});
      if(request.current.fingerprint!==path+body)request.current={fingerprint:path+body,key:crypto.randomUUID()};
      await ledgerRequest("/plans/"+path,{method:"POST",body,
        headers:{"Content-Type":"application/json","Idempotency-Key":request.current.key}});
      request.current={key:"",fingerprint:""};
      setMode(undefined);setEditing(undefined);setAction(undefined);setNotice(path.endsWith("/confirm")?"Операция записана.":"План обновлён.");
      retry(n=>n+1);
      if(path.endsWith("/confirm"))onRefresh();
    }catch(e){setError(e instanceof Error && !(e instanceof TypeError)?e.message:"Проверьте результат перед повтором.");}
    finally{pending.current=false;setBusy(false);}
  }
  function ask(path:string,label:string,body?:object){
    setMode(undefined);setEditing(undefined);setAction({path,label,body});setError("");setNotice("");
  }
  return <section className="planning" aria-labelledby="plans-heading">
    <div className="ledger-head"><h2 id="plans-heading">Планы и лимиты</h2>
      <label>Месяц отчёта <input type="month" min="1900-01" max="9998-12" disabled={busy}
        value={month||plans?.month.slice(0,7)||""} onChange={e=>{selectMonth(e.target.value);setNotice("");}}/></label>
      {month&&<button className="ghost-button" disabled={busy} onClick={()=>selectMonth("")}>Текущий месяц</button>}
    </div>
    {error&&<p role="alert">{error} <button className="ghost-button" disabled={busy} onClick={()=>retry(n=>n+1)}>Обновить</button></p>}
    {notice&&<p role="status">{notice}</p>}
    {!plans&&!error&&<p>Загружаем планы…</p>}
    {plans&&<>
      <p>Порог предупреждения — {plans.threshold}%. Переводы и записи без валюты в расходы не входят.</p>
      <div className="history-tools">
        {(Object.keys(title) as Mode[]).map(k=><button key={k} className="ghost-button" disabled={busy}
          aria-pressed={mode===k} onClick={()=>{setAction(undefined);setEditing(undefined);setMode(mode===k&&!editing?undefined:k);setError("");setNotice("");}}>{title[k]}</button>)}
      </div>
      {mode&&<form key={editing?.id??mode} className="library-form" onSubmit={e=>{
        e.preventDefault();
        try{
          const body=planBody(mode,new FormData(e.currentTarget),plans);
          void (editing?save("rules/"+editing.id+"/edit",{...body,version:editing.version}):save(mode,body));
        }
        catch(e){setError(e instanceof Error?e.message:"Проверьте форму.");}
      }}>
        {mode!=="budgets"&&<label>Название<input name="name" required maxLength={100} defaultValue={editing?.name}/></label>}
        {mode!=="budgets"&&<label>Счёт<select required name="wallet" defaultValue={editing?.wallet_id??""}>
          <option value="">{accounts.length?"Выберите счёт":"Нужен активный счёт"}</option>
          {accounts.map(w=><option key={w.id} value={w.id}>{w.name} · {w.currency}</option>)}</select></label>}
        {mode!=="goals"&&<label>Категория<select name="category" required={mode==="rules"} defaultValue={editing?.category_id??""}>
          <option value="">{mode==="budgets"?"Все расходы":"Выберите категорию"}</option>
          {categories.filter(c=>mode==="rules"||c.type==="expense").map(c=><option key={c.id} value={c.id}>
            {c.type==="income"?"+":"−"} {c.name}</option>)}</select></label>}
        {mode==="budgets"&&<label>Валюта лимита<select name="currency">
          {currencies.map(currency=><option key={currency}>{currency}</option>)}</select></label>}
        <label>Сумма<input name="amount" required inputMode="decimal" placeholder="0,00"/></label>
        {mode==="rules"&&<label>Интервал<select name="cadence" defaultValue={editing?.cadence??"month"}>{Object.entries(cycle).map(([v,n])=>
          <option key={v} value={v}>{n}</option>)}</select></label>}
        {mode==="rules"&&<>
          <label>Шаг интервала<input name="interval" type="number" min="1" max="365" required defaultValue={editing?.interval_count??1}/></label>
          <label>Напомнить в Telegram за столько дней<input name="reminder" type="number" min="0" max="30" placeholder="Выключено"
            defaultValue={editing?.remind_days??""}/></label>
        </>}
        {mode!=="budgets"&&<label>{mode==="rules"?"Ближайшая дата":"Срок цели, необязательно"}
          <input type="date" name="date" defaultValue={editing?.next_due} required={mode==="rules"} min="1900-01-01" max="9998-12-31"/></label>}
        {mode==="budgets"&&<p>Если лимит уже задан для этой категории, месяца и валюты, сумма заменит прежнюю.</p>}
        <button className="primary-button" disabled={busy}>{busy?"Сохраняем…":"Сохранить"}</button>
      </form>}
      <div className="plan-cards">
        <article><h3>Расходы за месяц</h3><small>{date(plans.month)} · {plans.timezone}</small>
          {!plans.budgets.length&&<p>Лимиты не заданы.</p>}
          {plans.budgets.map(b=><div key={b.id} data-state={b.state}>
            <strong>{b.name??"Все расходы"}</strong>
            <span>{money(b.spent,b.currency)} из {money(b.amount,b.currency)}</span>
            <Progress value={b.spent} target={b.amount}/>
            <small>{b.state==="over"?"Превышение на "+money(b.remaining.slice(1),b.currency):
              (b.state==="near"?"Порог достигнут. ":"")+"Осталось "+money(b.remaining,b.currency)}</small>
          </div>)}</article>
        <article><h3>Цели</h3><small>Показан весь остаток счёта. Деньги не резервируются.</small>
          {!plans.goals.length&&<p>Целей пока нет.</p>}
          {plans.goals.map(g=><div key={g.id}><strong>{g.name}</strong><small>{g.wallet}{g.due_date?" · до "+date(g.due_date):""}</small>
            <span>{money(g.balance,g.currency)} из {money(g.target,g.currency)}</span>
            <Progress value={g.balance} target={g.target}/>
            <button disabled={busy} className="ghost-button" onClick={()=>ask("goals/"+g.id+"/archive?version="+g.version,"Архивировать цель «"+g.name+"»?")}>В архив</button>
          </div>)}</article>
        <article><h3>Подписки</h3><small>Платёж записывается после подтверждения.</small>
          {!plans.rules.length&&<p>Расписание пусто.</p>}
          {plans.rules.map(r=><div key={r.id}><strong>{r.name} · {r.type==="income"?"+":"−"}{money(r.amount,r.currency)}</strong>
            <small>{r.wallet} · {cycle[r.cadence]} × {r.interval_count} · {date(r.next_due)} · {r.local_zone}
              {!r.enabled?" · Пауза":""}{r.remind_days===null?"":" · Telegram, дней до платежа "+r.remind_days}</small>
            {!r.available&&<small>Счёт или категория в архиве</small>}
            {r.enabled&&r.available&&r.due&&<button disabled={busy} className="primary-button"
              onClick={()=>ask("rules/"+r.id+"/confirm","Записать "+(r.type==="income"?"доход":"расход")+" «"+r.name+"» на "+money(r.amount,r.currency)+" по счёту «"+r.wallet+"» за "+date(r.next_due)+"?",{due:r.next_due,confirm:true,version:r.version})}>Записать</button>}
            <button disabled={busy} className="ghost-button" onClick={()=>{setAction(undefined);setEditing(r);setMode("rules");}}>Изменить</button>
            {r.enabled&&<button disabled={busy} className="ghost-button"
              onClick={()=>ask("rules/"+r.id+"/skip","Пропустить платёж «"+r.name+"» за "+date(r.next_due)+"?",{due:r.next_due,version:r.version})}>Пропустить</button>}
            <button disabled={busy} className="ghost-button"
              onClick={()=>ask("rules/"+r.id+(r.enabled?"/pause":"/resume")+"?version="+r.version,
                (r.enabled?"Приостановить «":"Возобновить «")+r.name+"»?")}>{r.enabled?"Пауза":"Возобновить"}</button>
            <button disabled={busy} className="ghost-button"
              onClick={()=>ask("rules/"+r.id+"/archive?version="+r.version,"Удалить расписание «"+r.name+"»? Прошлые платежи сохранятся.")}>Удалить</button>
          </div>)}</article>
        <article><h3>Календарь подписок</h3>
          {!plans.calendar?.length&&<p>На этот месяц платежей в расписании нет.</p>}
          {plans.calendar?.map(r=><div key={r.rule_id+"/"+r.due}><strong>{date(r.due)} · {r.name}</strong>
            <span>{r.type==="income"?"+":"−"}{money(r.amount,r.currency)}</span></div>)}
        </article>
        <article><h3>Прогноз по расписанию</h3>
          {!plans.forecast?.length&&<p>В этом году платежей в расписании нет.</p>}
          {plans.forecast?.map(r=><div key={r.period+"/"+r.currency+"/"+r.type}>
            <strong>{r.period==="year"?"Год":"Месяц"} · {r.currency}</strong>
            <span>{r.type==="income"?"+":"−"}{money(r.amount,r.currency)}</span></div>)}
        </article>
        <article><h3>Подтверждённые платежи</h3>
          {!plans.paid?.length&&<p>За этот год платежей нет.</p>}
          {plans.paid?.map(r=><div key={r.currency+"/"+r.type}><strong>{r.currency} · {r.type==="income"?"Доходы":"Расходы"}</strong>
            <span>Месяц {money(r.month,r.currency)} · Год {money(r.year,r.currency)}</span></div>)}
        </article>
      </div>
      {action&&<div className="history-confirm" role="group" aria-label="Подтверждение">
        <span>{action.label}</span><button className="ghost-button" disabled={busy} onClick={()=>setAction(undefined)}>Отмена</button>
        <button className="primary-button" disabled={busy} onClick={()=>save(action.path,action.body)}>Подтвердить</button>
      </div>}
    </>}
  </section>;
}

import { bearerHeader, browserFetch } from "./nativeAuth";
import { useEffect, useRef, useState } from "react";
import type { FormEvent } from "react";
import { Wallet, CreditCard, Banknote, Landmark, PiggyBank, Coins, Pencil, Plus, ArrowLeftRight, X, Archive } from "lucide-react";
import { getAccessToken } from "./auth";
import "./wallets.css";
import NewEntry from "./NewEntry";
import { currencies, type Category } from "./domain";

const kinds = { cash: "Наличные", card: "Карта", savings: "Накопительный счёт", deposit: "Вклад", electronic: "Электронный кошелёк", custom: "Другой" };
const icons = { wallet: Wallet, card: CreditCard, cash: Banknote, bank: Landmark, savings: PiggyBank, coins: Coins };
const colors = ["#88D9BF","#8CC8FF","#FFBC86","#C3ADFF","#FF9DB2","#D7DF87"];
type Account = { id:number; name:string; kind:keyof typeof kinds; currency:string; icon:keyof typeof icons; color:string; balance:string; archived:boolean; version:number };
type Valuation = { currency:string; subtotal:string; complete:boolean; missing:string[]; as_of:string|null; stale:boolean; source_url:string|null };
type Mode = "create"|"edit"|"move";
const base = import.meta.env.VITE_API_BASE_URL ?? "/api";

export function moneyText(value:string, currency:string) {
  const [whole, fraction=""] = value.split(".");
  const decimals = fraction.replace(/0+$/,"");
  const amount = whole.replace(/\B(?=(\d{3})+(?!\d))/g," ") + (decimals ? "," + decimals.padEnd(2,"0") : "");
  return amount + (currency === "RUB" || currency === "₽" ? "₽" : " " + currency);
}

export async function ledgerRequest(path:string, options:RequestInit={}) {
  const token=await getAccessToken();
  const response=await browserFetch(base+path,{...options,redirect:"error",cache:"no-store",headers:{
    ...options.headers, ...bearerHeader(token), Accept:"application/json"
  }});
  if(path==="/entries" && response.status===404)throw new Error("Счёт или категория недоступны. Обновите страницу.");
  if(options.method==="DELETE" && path.startsWith("/wallets/") && response.status===409) {
    const body = await response.json().catch(()=>null);
    if(body?.detail==="Wallet is in use") throw new Error("У счёта есть начальный остаток или связанные записи. Его можно перенести в архив.");
  }
  if(!response.ok) throw new Error(response.status===409 ? "Данные изменились или название уже занято. Обновите список." :
    response.status===422 ? "Проверьте сумму, название и валюту." :
    response.status===401 || response.status===403 ? "Сессия истекла. Войдите заново." :
    "Не удалось подтвердить результат. Обновите список перед повтором.");
  return response.json();
}

export default function Wallets({ refresh, categories=[], onRefresh }: {
  refresh:object; categories?:Category[]; onRefresh?:()=>void
}) {
  const [confirmDelete,setConfirmDelete]=useState(false);
  const [items,setItems]=useState<Account[]>([]);
  const [valuation,setValuation]=useState<Valuation>();
  const [valuationUnavailable,setValuationUnavailable]=useState(false);
  const [archive,setArchive]=useState(false);
  const [mode,setMode]=useState<Mode>("create");
  const [editing,setEditing]=useState<Account>();
  const [from,setFrom]=useState(0);
  const [target,setTarget]=useState(0);
  const [loading,setLoading]=useState(true);
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const [reload,setReload]=useState(0);
  const [color,setColor]=useState(colors[0]);
  const [icon,setIcon]=useState<keyof typeof icons>("wallet");
  const dialog=useRef<HTMLDialogElement>(null);
  const pending=useRef(false);
  const [formId,setFormId]=useState(0);
  const key=useRef("");
  const previous=useRef("");
  useEffect(()=>{
    let live=true;
    setLoading(true); setError("");
    async function read(){
      let rows:Account[]=[];
      for(;;){
        const page:Account[]=await ledgerRequest("/wallets?limit=200&archived="+archive+"&after="+(rows.at(-1)?.id??0));
        if(!live) return;
        rows=rows.concat(page);
        if(page.length<200) break;
      }
      setItems(rows);
    }
    read().catch(e=>{if(live){setError(e.message);setItems([])}}).finally(()=>{if(live)setLoading(false)});
    return ()=>{live=false};
  },[archive,refresh,reload]);
  useEffect(()=>{
    let live=true;
    setValuation(undefined);
    setValuationUnavailable(false);
    if(!archive)ledgerRequest("/wallets/valuation")
      .then(data=>{if(live)setValuation(data)})
      .catch(()=>{if(live)setValuationUnavailable(true)});
    return ()=>{live=false};
  },[archive,refresh,reload]);
  const targets=items.filter(a=>a.id!==from);
  const destination=targets.find(a=>a.id===target) ?? targets[0];
  const source=items.find(a=>a.id===from);
  const crossCurrency=Boolean(source && destination && source.currency!==destination.currency);
  function open(next:Mode,item?:Account) {
    setFormId(v=>v+1);setConfirmDelete(false);setEditing(item);setMode(next);setFrom(items[0]?.id??0);setTarget(0);
    setIcon(item && Object.hasOwn(icons,item.icon) ? item.icon : "wallet");setColor(item?.color??colors[0]);
    setError("");setNotice("");key.current=crypto.randomUUID();previous.current="";
    dialog.current?.showModal();
  }
  async function submit(e:FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if(pending.current || confirmDelete)return;
    const data=new FormData(e.currentTarget);
    const field=(n:string)=>String(data.get(n)??"").trim();
    const amount=field("amount").replace(",",".");
    const shared={name:field("name"),icon,color};
    const body=JSON.stringify(mode==="move"?{from_wallet:from,to_wallet:destination?.id,amount,
      ...(crossCurrency?{exchange_rate:field("exchange_rate").replace(",",".")}:{})}:
      mode==="edit"?{...shared,version:editing?.version,archived:field("archive")==="on"}:
      {...shared,currency:field("currency"),kind:field("kind"),opening_balance:amount});
    if(previous.current && previous.current!==body)key.current=crypto.randomUUID();
    previous.current=body;
    pending.current=true;setSaving(true);setError("");
    try {
      await ledgerRequest(mode==="move"?"/transfers":mode==="edit"?"/wallets/"+editing!.id:"/wallets",{
        method:mode==="edit"?"PUT":"POST", body,
        headers:{"Content-Type":"application/json","Idempotency-Key":key.current}
      });
      dialog.current?.close();setNotice(mode==="move"?"Перевод выполнен":"Счёт сохранён");setReload(v=>v+1);onRefresh?.();
    } catch(e) {setError(e instanceof Error?e.message:"Не удалось сохранить")}
    finally {pending.current=false;setSaving(false)}
  }
  async function deleteWallet() {
    if(!editing || pending.current)return;
    pending.current=true;setSaving(true);setError("");
    try {
      await ledgerRequest("/wallets/"+editing.id+"?version="+editing.version,{method:"DELETE"});
      dialog.current?.close();setNotice("Счёт удалён");setReload(v=>v+1);onRefresh?.();
    } catch(e) {setError(e instanceof Error?e.message:"Не удалось удалить счёт")}
    finally {pending.current=false;setSaving(false)}
  }
  return <section id="wallets" className="ledger">
    <div className="ledger-head"><h2>Счета</h2>
      <button className="ghost-button" aria-pressed={archive} onClick={()=>{setLoading(true);setNotice("");setArchive(!archive)}}><Archive/>{archive?"К активным":"Архив"}</button>
      {!archive && !loading && items.length>1 && <button className="ghost-button" onClick={()=>open("move")}><ArrowLeftRight/>Перевести</button>}
      {!archive && <button className="primary-button" onClick={()=>open("create")}><Plus/>Новый счёт</button>}
      {!archive && <NewEntry accounts={items} categories={categories} loading={loading}
        send={(body,key)=>ledgerRequest("/entries",{method:"POST",body,
          headers:{"Content-Type":"application/json","Idempotency-Key":key}})}
        onSaved={()=>{setNotice("Операция добавлена");setReload(v=>v+1);onRefresh?.()}} />}
    </div>
    <p>Остатки учитывают начальную сумму, переводы и операции по счёту.</p>
    {!archive && valuation && <div>
      <strong>{valuation.complete?"Оценка остатков":"Частичная оценка"} · {moneyText(valuation.subtotal,valuation.currency)}</strong>
      {!valuation.complete && <p>Нет курса для {valuation.missing.join(", ")}.</p>}
      {valuation.as_of && valuation.source_url && <p><a href={valuation.source_url}>Курсы Банка России</a> · {valuation.as_of}
        {valuation.stale && " · последний доступный курс"}</p>}
    </div>}
    {!archive && valuationUnavailable && <p>Общая оценка временно недоступна.</p>}
    {notice && <p role="status">{notice}</p>}
    {error && !dialog.current?.open && <p role="alert">{error} <button className="ghost-button" onClick={()=>setReload(v=>v+1)}>Обновить</button></p>}
    {loading?<p role="status">Загружаем счета…</p>:items.length?items.map(a=>{
      const Icon=Object.hasOwn(icons,a.icon)?icons[a.icon]:Wallet;
      return <div key={a.id} className="ledger-row">
        <Icon color={a.color??colors[0]}/><div><strong>{a.name}</strong><small>{kinds[a.kind]} · № {a.id}</small></div>
        <b>{moneyText(a.balance,a.currency)}</b>
        <button className="ghost-button" aria-label={"Изменить счёт "+a.name} onClick={()=>open("edit",a)}><Pencil/></button>
      </div>
    }):!error && <p>{archive?"В архиве пока нет счетов.":"Добавьте первый счёт и укажите начальный остаток."}</p>}
    <dialog ref={dialog} aria-labelledby="wallet-title" onCancel={e=>{if(saving)e.preventDefault()}} onClose={()=>setError("")}>
      <form key={formId} onSubmit={submit}>
        <div className="ledger-head"><h2 id="wallet-title">{mode==="move"?"Между счетами":mode==="edit"?"Изменить счёт":"Новый счёт"}</h2>
        <button type="button" className="ghost-button" disabled={saving} aria-label="Закрыть" onClick={()=>dialog.current?.close()}><X/></button></div>
        {mode==="move"?<>
          <label>Откуда<select value={from} onChange={e=>{setFrom(Number(e.target.value));setTarget(0)}}>{items.map(a=><option key={a.id} value={a.id}>{a.name} · {a.currency}</option>)}</select></label>
          <label>Куда<select name="target" required value={destination?.id??""} onChange={e=>setTarget(Number(e.target.value))}>{targets.map(a=><option key={a.id} value={a.id}>{a.name} · {a.currency}</option>)}</select></label>
          {crossCurrency && source && destination && <label key={source.id+"/"+destination.id}>Курс ({destination.currency} за 1 {source.currency})<input name="exchange_rate" required inputMode="decimal" maxLength={29} pattern="[0-9]+([.,][0-9]{1,12})?"/></label>}
        </>:<>
          <label>Название<input name="name" required maxLength={100} defaultValue={editing?.name}/></label>
          {mode==="create" && <div className="ledger-pair">
            <label>Тип<select name="kind">{Object.entries(kinds).map(([v,n])=><option key={v} value={v}>{n}</option>)}</select></label>
            <label>Валюта<select name="currency">{currencies.map(c=><option key={c}>{c}</option>)}</select></label>
          </div>}
          <fieldset><legend>Значок</legend>{Object.entries(icons).map(([v,Icon],i)=><button type="button" key={v} aria-pressed={icon===v} aria-label={["Кошелёк","Карта","Купюры","Банк","Копилка","Монеты"][i]} onClick={()=>setIcon(v as keyof typeof icons)}><Icon/></button>)}</fieldset>
          <fieldset><legend>Цвет</legend>{colors.map((c,i)=><button type="button" key={c} aria-pressed={color===c} aria-label={["Мята","Голубой","Персик","Сирень","Роза","Лайм"][i]} onClick={()=>setColor(c)}><span style={{background:c}}/></button>)}</fieldset>
        </>}
        {mode==="edit"?<label><input type="checkbox" name="archive" defaultChecked={editing?.archived}/> В архиве</label>:
          <label>{mode==="move"?"Сумма перевода":"Начальный остаток"}<input name="amount" required inputMode="decimal" maxLength={18} defaultValue={mode==="create"?"0":""} pattern={mode==="move"?"[0-9]+([.,][0-9]{1,2})?":"-?[0-9]+([.,][0-9]{1,2})?"}/></label>}
        {error && <p role="alert">{error}</p>}
        {confirmDelete ? <>
          <p>Удалить «{editing?.name}» навсегда? Удалить можно только счёт без начального остатка и связанных записей.</p>
          <div className="ledger-head">
            <button type="button" className="ghost-button" disabled={saving} onClick={()=>{setConfirmDelete(false);setError("")}}>Отмена</button>
            <button type="button" className="primary-button" disabled={saving} onClick={deleteWallet}>{saving?"Удаляем…":"Удалить навсегда"}</button>
          </div>
        </> : <div className="ledger-head">
          <button className="primary-button" disabled={saving}>{saving?"Сохраняем…":mode==="move"?"Подтвердить перевод":"Сохранить"}</button>
          {mode==="edit" && <button type="button" className="ghost-button" disabled={saving} onClick={()=>{setConfirmDelete(true);setError("")}}>Удалить счёт</button>}
        </div>}
      </form>
    </dialog>
  </section>
}

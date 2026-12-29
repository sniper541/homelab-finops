import { useEffect, useRef, useState, type FormEvent } from "react";
import { Plus, X } from "lucide-react";
import type { Category, Transaction } from "./domain";

export type Draft = {item:Transaction; mode:"edit"|"copy"};
type Props = {
  draft?:Draft;
  onDismiss?:()=>void;
  accounts: { id:number; name:string; currency:string; archived:boolean }[];
  categories: Category[];
  loading: boolean;
  send: (body:string, key:string)=>Promise<unknown>;
  onSaved: ()=>void;
};

function localTime(now:Date) {
  return new Date(now.getTime()-now.getTimezoneOffset()*60000).toISOString().slice(0,16);
}

export function entryPayload(data:FormData,draft?:Draft) {
  const field=(name:string)=>String(data.get(name)??"").trim();
  const amount=field("amount").replace(",",".");
  const category=field("category");
  const date=new Date(field("when"));
  if(!/^\d{1,12}(\.\d{1,2})?$/.test(amount) || !/[1-9]/.test(amount)
    || (!category && !field("name")) || !field("wallet") || localTime(date)!==field("when"))
    throw new Error("Проверьте сумму, категорию, счёт и местное время.");
  const names=field("tags").split(",").map(value=>value.trim().normalize("NFC")).filter(Boolean);
  if(names.length>12 || names.some(name=>Array.from(name).length>64) ||
      new Set(names.map(name=>name.toLowerCase())).size!==names.length)
    throw new Error("Укажите до 12 разных тегов длиной до 64 символов.");
  const original=draft?.mode==="edit"?draft.item:undefined;
  if(original && (!Number.isSafeInteger(original.version) || !original.version || original.deleted_at))
    throw new Error("Обновите историю перед изменением.");
  return {
    ...(data.has("tags")?{tags:names}:{}),
    ...(original?{version:original.version}:{}),
    type:field("type"), wallet_id:Number(field("wallet")), amount,
    ...(category?{category_id:Number(category)}:{new_category:field("name")}),
    occurred_at:original && localTime(new Date(original.occurred_at))===field("when") ? original.occurred_at : date.toISOString(), description:field("description")||null
  };
}

export default function NewEntry({accounts,categories,loading,send,onSaved,draft,onDismiss}:Props) {
  const dialog=useRef<HTMLDialogElement>(null);
  const retry=useRef({body:"",key:""});
  const pending=useRef(false);
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState("");
  const [type,setType]=useState("expense");
  const [category,setCategory]=useState("");
  const [when,setWhen]=useState("");
  const editing=draft?.mode==="edit";
  const item=draft?.item;
  const usable=accounts.filter(a=>!a.archived && (!editing || !item?.currency || item.currency===a.currency));
  const options=categories.filter(c=>c.type===type && c.is_active!==false);
  useEffect(()=>{
    if(!item)return;
    setType(item.category.type);
    setCategory(categories.some(c=>c.id===item.category.id && c.is_active!==false)?String(item.category.id):"");
    setWhen(localTime(editing?new Date(item.occurred_at):new Date()));
    dialog.current?.showModal();
  },[draft]);

  function choose(kind:string) {
    setType(kind);
    const first=categories.find(c=>c.type===kind && c.is_active!==false);
    setCategory(first?String(first.id):"");
  }

  async function submit(e:FormEvent<HTMLFormElement>) {
    e.preventDefault();
    if(pending.current)return;
    pending.current=true;
    setSaving(true);
    setError("");
    try {
      const body=JSON.stringify(entryPayload(new FormData(e.currentTarget),draft));
      if(retry.current.body!==body) retry.current={body,key:crypto.randomUUID()};
      await send(body,retry.current.key);
      retry.current={body:"",key:""};
      dialog.current?.close();
      onSaved();
    } catch (reason) {
      setError(reason instanceof TypeError || reason instanceof SyntaxError ?
        "Ответ не получен. Повторите отправку без изменения полей или проверьте историю." :
        reason instanceof Error?reason.message:"Не удалось сохранить операцию.");
    } finally {
      pending.current=false;
      setSaving(false);
    }
  }

  return <>
    {!draft && usable.length>0 && <button id="new-entry" className="primary-button" disabled={loading} onClick={()=>{
      dialog.current?.querySelector("form")?.reset();
      setError("");choose("expense");setWhen(localTime(new Date()));
      dialog.current?.showModal();
    }}><Plus/>Добавить операцию</button>}
    <dialog ref={dialog} onClose={onDismiss} aria-labelledby={draft?"draft-title":"entry-title"} onCancel={e=>{if(saving)e.preventDefault()}}>
      <form onSubmit={submit}>
        <div className="ledger-head"><h2 id={draft?"draft-title":"entry-title"}>{editing?"Изменить операцию":draft?"Копия операции":"Новая операция"}</h2>
          <button type="button" className="ghost-button" aria-label="Закрыть операцию"
            disabled={saving} onClick={()=>dialog.current?.close()}><X/></button></div>
        <div className="ledger-pair">
          <label>Тип операции<select name="type" value={type} onChange={e=>choose(e.target.value)}>
            <option value="expense">Расход</option><option value="income">Доход</option>
          </select></label>
          <label>Сумма в валюте счёта<input required name="amount" defaultValue={item?.amount_text} inputMode="decimal" placeholder="0,00" maxLength={15}/></label>
        </div>
        {draft && !usable.length && <p role="alert">Нужен активный счёт в валюте операции.</p>}
        {item && !item.wallet_id && <p>У исходной записи нет счёта. Выберите его вручную, чтобы сумма вошла в остаток.</p>}
        <label>Счёт<select required name="wallet" defaultValue={item ? (usable.some(a=>a.id===item.wallet_id)?String(item.wallet_id):"") : undefined}>
          {draft && <option value="" disabled>Выберите счёт</option>}
          {usable.map(a=><option key={a.id} value={a.id}>{a.name} · {a.currency}</option>)}
        </select></label>
        <label>Категория<select name="category" value={category} onChange={e=>setCategory(e.target.value)}>
          {options.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}
          <option value="">Создать категорию</option>
        </select></label>
        {!category && <label>Название категории<input required name="name" key={type} maxLength={100}/></label>}
        <label>Дата и время на устройстве<input required name="when" type="datetime-local"
          value={when} onChange={e=>setWhen(e.target.value)}/></label>
        <label>Комментарий<input name="description" defaultValue={item?.description??""} placeholder="Необязательно" maxLength={500}/></label>
        <label>Теги через запятую<input name="tags" autoComplete="off" defaultValue={item?.tags?.join(", ")??""}
          placeholder="Например, отпуск, семья"/></label>
        {error && <p role="alert">{error}</p>}
        <button className="primary-button" disabled={saving||loading||!usable.length}>
          {saving?"Сохраняем…":editing?"Сохранить изменения":draft?"Создать копию":type==="income"?"Записать доход":"Записать расход"}
        </button>
      </form>
    </dialog>
  </>;
}

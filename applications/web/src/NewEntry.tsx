import { useRef, useState, type FormEvent } from "react";
import { Plus, X } from "lucide-react";
import type { Category } from "./domain";

type Props = {
  accounts: { id:number; name:string; currency:string; archived:boolean }[];
  categories: Category[];
  loading: boolean;
  send: (body:string, key:string)=>Promise<unknown>;
  onSaved: ()=>void;
};

function localTime(now:Date) {
  return new Date(now.getTime()-now.getTimezoneOffset()*60000).toISOString().slice(0,16);
}

export function entryPayload(data:FormData) {
  const field=(name:string)=>String(data.get(name)??"").trim();
  const amount=field("amount").replace(",",".");
  const category=field("category");
  const date=new Date(field("when"));
  if(!/^\d{1,12}(\.\d{1,2})?$/.test(amount) || !/[1-9]/.test(amount)
    || (!category && !field("name")) || !field("wallet") || localTime(date)!==field("when"))
    throw new Error("Проверьте сумму, категорию, счёт и местное время.");
  return {
    type:field("type"), wallet_id:Number(field("wallet")), amount,
    ...(category?{category_id:Number(category)}:{new_category:field("name")}),
    occurred_at:date.toISOString(), description:field("description")||null
  };
}

export default function NewEntry({accounts,categories,loading,send,onSaved}:Props) {
  const dialog=useRef<HTMLDialogElement>(null);
  const retry=useRef({body:"",key:""});
  const pending=useRef(false);
  const [saving,setSaving]=useState(false);
  const [error,setError]=useState("");
  const [type,setType]=useState("expense");
  const [category,setCategory]=useState("");
  const [when,setWhen]=useState("");
  const usable=accounts.filter(a=>!a.archived && a.currency==="RUB");
  const options=categories.filter(c=>c.type===type && c.is_active!==false);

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
      const body=JSON.stringify(entryPayload(new FormData(e.currentTarget)));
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
    {usable.length>0 && <button className="primary-button" disabled={loading} onClick={()=>{
      dialog.current?.querySelector("form")?.reset();
      setError("");choose("expense");setWhen(localTime(new Date()));
      dialog.current?.showModal();
    }}><Plus/>Добавить операцию</button>}
    <dialog ref={dialog} aria-labelledby="entry-title" onCancel={e=>{if(saving)e.preventDefault()}}>
      <form onSubmit={submit}>
        <div className="ledger-head"><h2 id="entry-title">Новая операция</h2>
          <button type="button" className="ghost-button" aria-label="Закрыть операцию"
            disabled={saving} onClick={()=>dialog.current?.close()}><X/></button></div>
        <div className="ledger-pair">
          <label>Тип операции<select name="type" value={type} onChange={e=>choose(e.target.value)}>
            <option value="expense">Расход</option><option value="income">Доход</option>
          </select></label>
          <label>Сумма, ₽<input required name="amount" inputMode="decimal" placeholder="0,00" maxLength={15}/></label>
        </div>
        <label>Счёт<select required name="wallet">
          {usable.map(a=><option key={a.id} value={a.id}>{a.name} · RUB</option>)}
        </select></label>
        <label>Категория<select name="category" value={category} onChange={e=>setCategory(e.target.value)}>
          {options.map(c=><option key={c.id} value={c.id}>{c.name}</option>)}
          <option value="">Создать категорию</option>
        </select></label>
        {!category && <label>Название категории<input required name="name" key={type} maxLength={100}/></label>}
        <label>Дата и время на устройстве<input required name="when" type="datetime-local"
          value={when} onChange={e=>setWhen(e.target.value)}/></label>
        <label>Комментарий<input name="description" placeholder="Необязательно" maxLength={500}/></label>
        {error && <p role="alert">{error}</p>}
        <button className="primary-button" disabled={saving||loading||!usable.length}>
          {saving?"Сохраняем…":type==="income"?"Записать доход":"Записать расход"}
        </button>
      </form>
    </dialog>
  </>;
}

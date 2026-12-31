import { useState } from "react";
import type { Category,CategoryType } from "./domain";
import { ledgerRequest } from "./Wallets";
import "./library.css";

export function categoryBody(data:FormData, item?:Category) {
  const field=(k:string)=>String(data.get(k)??"").trim();
  const parent=field("parent");
  const order=Number(field("order"));
  if(!field("name")|| !Number.isInteger(order) || Math.abs(order)>100000 ||
    (parent && (!Number.isSafeInteger(Number(parent)) || Number(parent)<1)))
    throw new Error("Проверьте название, группу и порядок.");
  return {name:field("name"),icon:field("icon")||null,color:field("color")||null,
    parent_id:parent?Number(parent):null,sort_order:order,
    ...(item?{version:item.version}:{type:field("kind")})};
}

export default function CategoryLibrary({items,onRefresh}:{items:Category[];onRefresh:()=>void}) {
  const [kind,setKind]=useState<CategoryType>("expense");
  const [archive,setArchive]=useState<Category[]|null>(null);
  const [draft,setDraft]=useState<Category|null>();
  const [confirm,setConfirm]=useState<Category|"defaults">();
  const [busy,setBusy]=useState(false);
  const [status,setStatus]=useState("");
  const [error,setError]=useState("");
  const [query,setQuery]=useState("");
  const visible=(archive??items).filter(row=>row.type===kind && row.name.toLowerCase().includes(query.trim().toLowerCase()));
  function clear(){setDraft(undefined);setConfirm(undefined);setStatus("");setError("");}
  async function run(action:"archive"|"save"|"confirm",data?:FormData) {
    if(busy)return;
    setBusy(true);setError("");setStatus("");
    try {
      if(action==="archive"){
        setArchive(archive?null:await ledgerRequest("/categories?archived=true"));
        clear();setQuery("");return;
      }
      if(action==="save" && data){
        await ledgerRequest(draft?"/categories/"+draft.id:"/categories",{
          method:draft?"PATCH":"POST",headers:{"Content-Type":"application/json"},
          body:JSON.stringify(categoryBody(data,draft??undefined))
        });
        setStatus("Категория сохранена.");
      }else if(confirm==="defaults"){
        const result=await ledgerRequest("/categories/defaults",{method:"POST"});
        setStatus("Добавлено категорий — "+result.added+".");
      }else if(confirm){
        if(!confirm.version)throw new Error("Обновите список.");
        const path="/categories/"+confirm.id+(archive?"/restore":"")+"?version="+encodeURIComponent(confirm.version);
        await ledgerRequest(path,{method:archive?"POST":"DELETE"});
        if(archive)setArchive(archive.filter(c=>c.id!==confirm.id));
        setStatus(archive?"Категория восстановлена.":"Категория в архиве. Операции сохранены.");
      }
      setDraft(undefined);setConfirm(undefined);onRefresh();
    } catch(e) {
      setError(e instanceof TypeError?"Обновите список и проверьте результат.":e instanceof Error?e.message:"Не удалось сохранить.");
    } finally {setBusy(false);}
  }
  return <details className="category-library">
    <summary>Категории · {items.length}</summary>
    <p>{archive
      ? "Верните категорию из архива, чтобы снова выбирать её в кабинете и боте."
      : "Уберите ненужную категорию из списка в кабинете и боте. Все прошлые операции с ней останутся в истории и отчётах."}</p>
    <div className="history-tools">
      {(["expense","income"] as const).map(type=><button key={type} className="ghost-button" aria-pressed={kind===type}
        disabled={busy} onClick={()=>{clear();setKind(type);setQuery("");}}>{type==="expense"?"Расходы":"Доходы"}</button>)}
      <button className="ghost-button" disabled={busy} onClick={()=>run("archive")}>{archive?"К активным":"Архив категорий"}</button>
      {!archive && <>
        <button className="primary-button" disabled={busy} onClick={()=>{clear();setDraft(null);}}>Новая категория</button>
        <button className="ghost-button" disabled={busy} onClick={()=>{clear();setConfirm("defaults");}}>Добавить базовый набор</button>
      </>}
    </div>
    {draft!==undefined && <form className="library-form" key={draft?.id??"new"}
        onSubmit={e=>{e.preventDefault();void run("save",new FormData(e.currentTarget));}}>
      <input type="hidden" name="kind" value={kind}/>
      <label>Название<input required maxLength={100} name="name" defaultValue={draft?.name}/></label>
      <label>Значок<input name="icon" maxLength={32} placeholder="Например, 🛒" defaultValue={draft?.icon??""}/></label>
      <label>Цвет<input type="color" name="color" defaultValue={draft?.color??"#88d9bf"}/></label>
      <label>Порядок<input name="order" type="number" min="-100000" max="100000" defaultValue={draft?.sort_order??0}/>
        <small>Чем меньше число, тем выше категория в списке.</small></label>
      <label>Родительская категория<select name="parent" defaultValue={draft?.parent_id??""}>
        <option value="">Без группы</option>
        {items.filter(c=>c.type===kind && !c.parent_id && c.id!==draft?.id).map(c=><option key={c.id} value={c.id}>{c.name}</option>)}
      </select></label>
      <div className="history-tools"><button className="primary-button" disabled={busy}>Сохранить</button>
        <button type="button" className="ghost-button" disabled={busy} onClick={clear}>Отмена</button></div>
    </form>}
    {confirm && <div className="history-confirm">
      <span>{confirm==="defaults"?"Добавить 23 категории расходов и 11 категорий доходов? Совпадающие названия будут пропущены.":
        archive?"Восстановить «"+confirm.name+"»?":`Убрать «${confirm.name}» из списка? Прошлые операции сохранятся.`}</span>
      {confirm!=="defaults" && !archive && items.some(row=>row.parent_id===confirm.id) &&
        <span>Сначала перенесите или архивируйте подкатегории.</span>}
      <button disabled={busy} className="ghost-button" onClick={()=>run("confirm")}>
        {confirm==="defaults"?"Добавить":archive?"Восстановить":"В архив"}</button>
      <button disabled={busy} className="ghost-button" onClick={clear}>Отмена</button>
    </div>}
    {error&&<p role="alert">{error}</p>}{status&&<p role="status">{status}</p>}
    <div className="history-tools"><input aria-label="Поиск категорий" type="search" value={query} onChange={e=>setQuery(e.target.value)} placeholder="Найти категорию"/></div>
    <div className="library-list">{visible.map(row=><div key={row.id}>
      <span style={{borderLeftColor:row.color??"#7894aa"}}>{row.icon} {row.parent_id && (archive??items).concat(items).find(c=>c.id===row.parent_id)?.name} {row.parent_id?" / ":""}{row.name}</span>
      {!archive&&<button className="ghost-button" disabled={busy} onClick={()=>{clear();setDraft(row);}}>Изменить</button>}
      <button className="ghost-button" disabled={busy} onClick={()=>{clear();setConfirm(row);}}>{archive?"Вернуть":"Убрать из списка"}</button>
    </div>)}</div>
    {!visible.length&&<p>Нет подходящих категорий.</p>}
  </details>;
}

import { bearerHeader, browserCredentials } from "./nativeAuth";
import { useEffect, useRef, useState } from "react";
import { History, RotateCcw, Trash2 } from "lucide-react";
import { getAccessToken } from "./auth";
import { formatDate } from "./domain";
import NewEntry, {type Draft} from "./NewEntry";
import type { Category, Transaction } from "./domain";
import { moneyText, ledgerRequest } from "./Wallets";
import "./history.css";

import type {Selection} from "./PeriodReport";

type Filter = {wallet_id?:number;category_id?:number; currency?:string; start?:string; end?:string; deleted: boolean; offset: number; kind: string; search: string; tag?:string; order?:string };
const initial = { deleted: false, offset: 0, kind: "", search: "" };
const pageSize = 8;
const base = import.meta.env.VITE_API_BASE_URL ?? "/api";

async function post(path: string, signal?: AbortSignal, data?: object) {
  const token = await getAccessToken();
  const response = await fetch(base + path, {
    method: "POST", credentials: browserCredentials("same-origin"), cache: "no-store", redirect: "error", signal,
    headers: { ...bearerHeader(token), "Content-Type": "application/json" },
    body: data ? JSON.stringify(data) : undefined
  });
  if (response.status === 409) throw new Error("Запись изменилась. Обновите список.");
  if (response.status === 401 || response.status === 403) throw new Error("Войдите снова.");
  if (!response.ok) throw new Error("Запрос не выполнен. Обновите список.");
  return response.json();
}

export function searchHistory(filter: Filter, signal: AbortSignal) {
  return post("/transactions/search", signal, { ...filter, kind: filter.kind || null, limit: pageSize + 1 });
}

export function changeHistory(item: Transaction, deleted: boolean) {
  if (!Number.isSafeInteger(item.id) || !Number.isSafeInteger(item.version) ||
      !item.version || item.version < 1 || Boolean(item.deleted_at) !== deleted)
    throw new Error("Обновите список перед изменением.");
  return post("/transactions/" + item.id + (deleted ? "/restore" : "/trash") + "?version=" + item.version);
}

export default function HistoryPanel({transactions, onRefresh, refreshing, categories=[], selection}: {
  selection?:Selection;
  categories?:Category[];
  transactions: Transaction[]; onRefresh: () => void; refreshing: boolean
}) {
  type Wallet = {id:number; currency:string; name:string; archived:boolean};
  const [editor,setEditor]=useState<{draft:Draft;accounts:Wallet[]}>();
  async function openEditor(draft:Draft) {
    if(lock.current || busy)return;
    lock.current=true;
    setSaving(true);setError("");setMessage("");setConfirm(null);
    try {
      const accounts:Wallet[]=[];
      for(;;) {
        const page:Wallet[]=await ledgerRequest("/wallets?archived=false&limit=200&after="+(accounts.at(-1)?.id??0));
        accounts.push(...page);
        if(page.length<200)break;
      }
      setEditor({draft,accounts});
    } catch {setError("Не удалось загрузить счета.");}
    finally {lock.current=false;setSaving(false);}
  }
  const [filter, setFilter] = useState<Filter | null>(null);
  const [rows, setRows] = useState<Transaction[]>([]);
  const [pending, setPending] = useState(false);
  const [saving, setSaving] = useState(false);
  const [confirm, setConfirm] = useState<number | null>(null);
  const [message, setMessage] = useState("");
  const [error, setError] = useState("");
  const lock = useRef(false);
  const deleted = !!filter?.deleted;
  const visible = filter ? rows : transactions;
  const busy = pending || saving || refreshing;

  useEffect(()=>{
    if(!selection)return;
    const {name,...criteria}=selection;
    select({...initial,...criteria});
    document.getElementById("history")?.focus();
  },[selection]);

  function select(next: Filter | null) {
    setConfirm(null);
    setRows([]);
    setMessage("");
    setError("");
    setFilter(next);
  }
  useEffect(() => {
    setConfirm(null);
    setPending(!!filter);
    if (!filter) return;
    const controller = new AbortController();
    setError("");
    setRows([]);
    searchHistory(filter, controller.signal).then(result => {
      if (!controller.signal.aborted) setRows(result);
    }).catch(() => {
      if (!controller.signal.aborted) setError("Не удалось загрузить историю. Обновите список.");
    }).finally(() => {
      if (!controller.signal.aborted) setPending(false);
    });
    return () => controller.abort();
  }, [filter, transactions]);

  async function apply(item: Transaction) {
    if (busy || lock.current || confirm !== item.id || !filter) return;
    lock.current = true;
    setSaving(true);
    setError("");
    setMessage("");
    try {
      await changeHistory(item, deleted);
      setMessage(deleted ? "Операция восстановлена." : "Операция в корзине. Её можно восстановить.");
      setRows([]);
      setFilter({...filter, offset: rows.length === 1 ? Math.max(0,filter.offset-pageSize) : filter.offset});
      onRefresh();
    } catch (e) {
      setError(e instanceof Error && !(e instanceof TypeError) ? e.message : "Проверьте результат после обновления.");
    } finally {
      lock.current = false;
      setConfirm(null);
      setSaving(false);
    }
  }

  return <section className="panel panel--wide history-panel" id="history" tabIndex={-1}>
    {editor && <div className="ledger">
      <NewEntry draft={editor.draft} accounts={editor.accounts} categories={categories}
        loading={false} onDismiss={()=>setEditor(undefined)} onSaved={()=>{
          setMessage(editor.draft.mode==="edit"?"Операция изменена.":"Копия создана.");
          setEditor(undefined);onRefresh();
        }} send={(body,key)=>{
          const editing=editor.draft.mode==="edit";
          return ledgerRequest(editing?"/entries/"+editor.draft.item.id:"/entries",{
            method:editing?"PUT":"POST", body,
            headers:{"Content-Type":"application/json","Idempotency-Key":key}
          });
        }}/>
    </div>}
    <div className="panel__header">
      <h2>{deleted ? "Корзина" : filter ? "Все операции" : "Последние операции"}</h2>
      <History aria-hidden="true"/>
    </div>
    <div className="history-tools">
      <button className="ghost-button" disabled={saving} onClick={() => select(filter && !deleted ? null : {...initial})}>
        {filter && !deleted ? "Свернуть" : "Все операции"}
      </button>
      <button className="ghost-button" disabled={saving} aria-pressed={deleted}
        onClick={() => select(deleted ? null : {...initial, deleted:true})}>
        <Trash2 aria-hidden="true"/>Корзина
      </button>
    </div>
    {filter?.category_id && selection && <div className="history-tools">
      <strong>{selection.name} · {selection.currency==="legacy"?"Без валюты":selection.currency}</strong>
      <span>{selection.start?selection.start+" — "+selection.end:"Всё время"}</span>
      <button className="ghost-button" disabled={saving} onClick={()=>select({...initial})}>Сбросить фильтры</button>
    </div>}
    {filter && <form className="history-tools" key={String(deleted)+"-"+filter.category_id+"-"+filter.currency+"-"+filter.start+"-"+selection?.tag+"-"+selection?.wallet_id} onSubmit={event => {
      event.preventDefault();
      if (saving) return;
      const data = new FormData(event.currentTarget);
      select({ ...filter, deleted, offset:0, search:String(data.get("search")).trim(), kind:String(data.get("kind")), tag:String(data.get("tag")).trim()||undefined, order:String(data.get("order")) });
    }}>
      <input type="search" name="search" aria-label="Категория, тег или комментарий" autoComplete="off"
        placeholder="Категория, тег или комментарий" maxLength={100} defaultValue={filter.search}/>
      <input type="search" name="tag" aria-label="Точный тег" placeholder="Точный тег" maxLength={64}
        autoComplete="off" defaultValue={filter.tag??""}/>
      <select name="order" aria-label="Порядок операций" defaultValue={filter.order??"recent"}>
        <option value="recent">Сначала новые</option><option value="oldest">Сначала старые</option>
        <option value="largest">По убыванию суммы</option><option value="smallest">По возрастанию суммы</option>
      </select>
      <select aria-label="Тип операции" name="kind" defaultValue={filter.kind}>
        <option value="">Все типы</option><option value="income">Доходы</option><option value="expense">Расходы</option>
      </select>
      <button className="ghost-button" disabled={saving}>Найти</button>
    </form>}
    {message && <p role="status">{message}</p>}
    {error && <p role="alert">{error} <button className="ghost-button" disabled={saving}
      onClick={() => select(filter && {...filter})}>Обновить</button></p>}
    {pending && <p role="status">Загружаем историю…</p>}
    {!pending && !error && !visible.length && <p className="empty-state">
      {filter?.search || filter?.tag || filter?.kind || filter?.offset ? "Ничего не найдено." : deleted ? "Корзина пуста." : "Пока нет операций."}
    </p>}
    {visible.slice(0,pageSize).map(item => {
      const income = item.category.type === "income";
      const amount = moneyText(item.amount_text ?? item.amount.toFixed(2), item.currency===null?"без валюты":item.currency??"₽");
      return <article className="history-item" key={item.id}>
        <div><strong>{item.description || item.category.name}</strong>
          <small>{item.category.name} · {item.local_time??formatDate(item.occurred_at)}</small>
          <small>№ {item.id}{item.source==="web"?" · Web":item.source==="telegram"?" · Telegram":""}
            {item.wallet_id ? " · "+(item.wallet_name??("Счёт № "+item.wallet_id)) : " · Без счёта"}</small>
          {!!item.tags?.length && <div className="entry-tags">{item.tags.map(tag=><span key={tag}>#{tag}</span>)}</div>}
        </div>
        <strong className={income ? "amount income" : "amount expense"}>{income ? "+" : "−"}{amount}</strong>
        {filter && !deleted && !confirm &&
          <div className="history-tools">
            <button className="ghost-button" disabled={busy || !item.version}
              onClick={()=>openEditor({item,mode:"edit"})}>Изменить</button>
            <button className="ghost-button" disabled={busy}
              onClick={()=>openEditor({item,mode:"copy"})}>Копировать</button>
          </div>}
        {filter && (confirm === item.id ? <div className="history-confirm">
          <span>{deleted ? "Вернуть операцию в баланс?" : "Переместить операцию в корзину? Сумма исключится из баланса."}</span>
          <button className="ghost-button" disabled={busy} onClick={() => setConfirm(null)}>Отмена</button>
          <button className="ghost-button" disabled={busy} onClick={() => apply(item)}>Подтвердить</button>
        </div> : <button className="ghost-button" disabled={busy || !item.version || !!error}
          aria-label={(deleted ? "Восстановить" : "В корзину") + " · " + item.category.name + " " + amount}
          onClick={() => setConfirm(item.id)}>
          {deleted ? <RotateCcw aria-hidden="true"/> : <Trash2 aria-hidden="true"/>}
        </button>)}
      </article>;
    })}
    {filter && (filter.offset > 0 || rows.length > pageSize) && <div className="history-tools">
      <button className="ghost-button" disabled={busy || filter.offset === 0}
        onClick={() => select({...filter,offset:filter.offset-pageSize})}>Назад</button>
      <span>{1+filter.offset/pageSize}</span>
      <button className="ghost-button" disabled={busy || rows.length <= pageSize}
        onClick={() => select({...filter,offset:filter.offset+pageSize})}>Далее</button>
    </div>}
  </section>;
}

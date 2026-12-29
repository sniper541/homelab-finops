import { bearerHeader, browserCredentials } from "./nativeAuth";
import {useEffect,useRef,useState} from "react";
import {getAccessToken} from "./auth";
import {ledgerRequest,moneyText} from "./Wallets";
import "./csv.css";

type Wallet={name:string;id:number;currency:string};
type Upload={csv:string;wallet_id:number};
type Preview={receipt:string;wallet:string;currency?:string;timezone:string;income:string;expense:string;
  rows:{row:number;date:string;category:string;type:string;amount:string;description:string|null}[]};
export const template="date;type;category;amount;description";
const api=import.meta.env.VITE_API_BASE_URL??"/api";

export async function upload<T>(file:Upload,signal:AbortSignal,receipt?:string):Promise<T>{
  const token=await getAccessToken();
  const response=await fetch(api+"/imports/csv/"+(receipt?"confirm":"preview"),{
    method:"POST",signal,credentials:browserCredentials(),redirect:"error",cache:"no-store",
    headers:{...bearerHeader(token),"Content-Type":"application/json"},
    body:JSON.stringify(receipt?{...file,receipt,confirm:true}:file)
  });
  if(response.status===422){
    const reason=await response.json().catch(()=>null);
    const line=reason?.detail?.row;
    throw new Error((Number.isSafeInteger(line)?"Строка "+line+". ":"")+"Проверьте формат, название активной категории и повторы строк.");
  }
  if(response.status===409)throw new Error("Есть уже импортированная строка или просмотр устарел. Проверьте историю.");
  if(response.status===429)throw new Error("Слишком много попыток. Повторите через 10 минут.");
  if(response.status===404)throw new Error("Проверьте выбранный счёт.");
  if(!response.ok)throw new Error("Проверьте историю и доступ к кабинету.");
  return response.json();
}

export function PreviewRows({data}:{data:Preview}){
  return <>
    <p>{data.wallet} · {data.timezone} · записей {data.rows.length}</p>
    <p>Доходы {moneyText(data.income,data.currency??"RUB")} · расходы {moneyText(data.expense,data.currency??"RUB")}</p>
    <div className="csv-rows" role="region" aria-label="Строки импорта" tabIndex={0}>
      {data.rows.map(r=><div key={r.row}>
        <small>{r.date.split("-").reverse().join(".")}</small>
        <span>{r.category}{r.description?" · "+r.description:""}</span>
        <strong>{r.type==="income"?"+":"−"}{moneyText(r.amount,data.currency??"RUB")}</strong>
      </div>)}
    </div>
  </>;
}

export default function CsvImport({onRefresh}:{onRefresh:()=>void}){
  const [accounts,setAccounts]=useState<Wallet[]>([]);
  const [pending,setPending]=useState<{data:Preview;file:Upload}>();
  const [error,setError]=useState("");
  const [status,setStatus]=useState("");
  const [busy,setBusy]=useState(false);
  const controller=useRef<AbortController|null>(null);
  useEffect(()=>()=>controller.current?.abort(),[]);
  async function run(action:"load"|"preview"|"confirm",form?:FormData){
    if(controller.current)return;
    const c=new AbortController();
    controller.current=c;
    setBusy(true);setError("");setStatus("");
    try{
      if(action==="load"){
        const rows:Wallet[]=[];
        while(!c.signal.aborted){
          const page=await ledgerRequest("/wallets?limit=200&after="+(rows.at(-1)?.id??0),{signal:c.signal});
          rows.push(...page);if(page.length<200)break;
        }
        const usable=rows;
        if(!usable.length)throw new Error("Сначала создайте счёт.");
        setAccounts(usable);
      }else if(action==="preview"&&form){
        const source=form.get("file");
        if(!(source instanceof File)||!source.size||source.size>131072)throw new Error("Выберите непустой CSV до 128 КиБ.");
        let csv:string;
        try{csv=new TextDecoder("utf-8",{fatal:true}).decode(await source.arrayBuffer());}
        catch{throw new Error("Сохраните CSV в кодировке UTF-8.");}
        const file={wallet_id:Number(form.get("wallet")),csv};
        const data=await upload<Preview>(file,c.signal);
        if(!c.signal.aborted)setPending({file,data});
      }else if(action==="confirm"&&pending){
        const result=await upload<{count:number}>(pending.file,c.signal,pending.data.receipt);
        if(c.signal.aborted)return;
        setPending(undefined);setAccounts([]);setStatus("Импортировано операций — "+result.count+".");onRefresh();
      }
    }catch(e){
      if(!c.signal.aborted)setError(e instanceof Error&&!(e instanceof TypeError||e instanceof SyntaxError)
        ?e.message:"Ответ не получен. Проверьте историю перед повтором.");
    }finally{controller.current=null;setBusy(false);}
  }
  return <details className="category-library csv-import" onToggle={e=>{
    if(!e.currentTarget.open&&!busy){setPending(undefined);setAccounts([]);setError("");}
  }}>
    <summary>Импорт операций из CSV</summary>
    <p>UTF-8, до 100 строк и 128 КиБ. Разделитель — точка с запятой. Первая строка файла</p>
    <code>{template}</code>
    <p>Дата в формате ГГГГ-ММ-ДД, тип income или expense, точное название активной категории, положительная сумма в валюте счёта и комментарий. Время — 12:00 по профилю.</p>
    {!pending&&!accounts.length&&<button className="ghost-button" disabled={busy} onClick={()=>run("load")}>Выбрать счёт и файл</button>}
    {!pending&&accounts.length>0&&<form className="library-form" onSubmit={e=>{e.preventDefault();void run("preview",new FormData(e.currentTarget));}}>
      <label>Счёт<select name="wallet" required disabled={busy}><option value="">Выберите счёт</option>
        {accounts.map(w=><option key={w.id} value={w.id}>{w.name} · {w.currency}</option>)}</select></label>
      <label>CSV<input name="file" type="file" accept=".csv,text/csv" required disabled={busy}/></label>
      <button className="primary-button" disabled={busy}>Предпросмотр</button>
    </form>}
    {pending&&<>
      <PreviewRows data={pending.data}/>
      <p>Проверьте каждую строку. Подтверждение доступно 10 минут. Проверка повторов охватывает только CSV-импорт.</p>
      <div className="history-tools">
        <button className="ghost-button" disabled={busy} onClick={()=>{setPending(undefined);setError("");}}>Отмена</button>
        <button className="primary-button" disabled={busy} onClick={()=>run("confirm")}>Подтвердить импорт</button>
      </div>
    </>}
    {error&&<p role="alert">{error}</p>}{status&&<p role="status">{status}</p>}
  </details>;
}

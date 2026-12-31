import { bearerHeader, browserFetch } from "./nativeAuth";
import {useEffect,useRef,useState} from "react";
import {getAccessToken} from "./auth";
import {ledgerRequest,moneyText} from "./Wallets";
import "./csv.css";

type Wallet={name:string;id:number;currency:string};
type Upload={csv:string;wallet_id:number};
type Preview={receipt:string;wallet:string;currency?:string;timezone:string;income:string;expense:string;
  count?:number;from_date?:string;to_date?:string;new_categories?:number;
  rows:{row:number;date:string;category:string;type:string;amount:string;description:string|null}[]};
export const template="date;type;category;amount;description";
const api=import.meta.env.VITE_API_BASE_URL??"/api";

export async function upload<T>(file:Upload,signal:AbortSignal,receipt?:string):Promise<T>{
  const token=await getAccessToken();
  const response=await browserFetch(api+"/imports/csv/"+(receipt?"confirm":"preview"),{
    method:"POST",signal,redirect:"error",cache:"no-store",
    headers:{...bearerHeader(token),"Content-Type":"application/json"},
    body:JSON.stringify(receipt?{...file,receipt,confirm:true}:file)
  });
  if(response.status===422){
    const reason=await response.json().catch(()=>null);
    const line=reason?.detail?.row;
    if(reason?.detail?.reason==="currency_mismatch"){
      throw new Error("Строка "+line+". Валюта операции отличается от валюты счёта.");
    }
    throw new Error((Number.isSafeInteger(line)?"Строка "+line+". ":"")+"Проверьте формат, название активной категории и повторы строк.");
  }
  if(response.status===413)throw new Error("Размер файла превышает лимит импорта.");
  if(response.status===409)throw new Error("Есть уже импортированная строка или просмотр устарел. Проверьте историю.");
  if(response.status===429)throw new Error("Слишком много попыток. Повторите через 10 минут.");
  if(response.status===404)throw new Error("Проверьте выбранный счёт.");
  if(!response.ok)throw new Error("Проверьте историю и доступ к кабинету.");
  return response.json();
}

export function PreviewRows({data}:{data:Preview}){
  return <>
    <p>{data.wallet} · {data.timezone} · операций {data.count??data.rows.length}</p>
    {data.from_date&&data.to_date&&<p>{data.from_date.split("-").reverse().join(".")} — {data.to_date.split("-").reverse().join(".")}</p>}
    {!!data.new_categories&&<p>Новых категорий — {data.new_categories}.</p>}
    <p>Доходы {moneyText(data.income,data.currency??"RUB")} · расходы {moneyText(data.expense,data.currency??"RUB")}</p>
    {data.count!==undefined&&data.count>data.rows.length&&<p>Первые {data.rows.length} строк из {data.count}.</p>}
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
        if(!(source instanceof File)||!source.size||source.size>1024*1024)throw new Error("Выберите непустой CSV до 1 МиБ.");
        let csv:string;
        try{
          const bytes=new Uint8Array(await source.arrayBuffer());
          const encoding=bytes[0]===0xff&&bytes[1]===0xfe?"utf-16le":
            bytes[0]===0xfe&&bytes[1]===0xff?"utf-16be":"utf-8";
          csv=new TextDecoder(encoding,{fatal:true}).decode(bytes);
        }catch{throw new Error("Загрузите оригинальный экспорт MoneyOK или CSV в UTF-8.");}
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
    <p>Загрузите экспорт MoneyOK целиком и выберите счёт. Минус означает расход. Недостающие категории будут созданы при импорте. Если в файле валюта не указана, применяется валюта счёта.</p>
    <details>
      <summary>Формат обычного CSV</summary>
      <p>UTF-8, до 100 строк и 128 КиБ. Разделитель — точка с запятой.</p>
      <code>{template}</code>
      <p>Дата ГГГГ-ММ-ДД, тип income или expense, точное название активной категории, положительная сумма в валюте счёта и комментарий.</p>
    </details>
    {!pending&&!accounts.length&&<button className="ghost-button" disabled={busy} onClick={()=>run("load")}>Выбрать счёт и файл</button>}
    {!pending&&accounts.length>0&&<form className="library-form" onSubmit={e=>{e.preventDefault();void run("preview",new FormData(e.currentTarget));}}>
      <label>Счёт<select name="wallet" defaultValue={accounts.length===1?accounts[0].id:""} required disabled={busy}><option value="">Выберите счёт</option>
        {accounts.map(w=><option key={w.id} value={w.id}>{w.name} · {w.currency}</option>)}</select></label>
      <label>CSV<input name="file" type="file" accept=".csv,text/csv" required disabled={busy}/></label>
      <button className="primary-button" disabled={busy}>Предпросмотр</button>
    </form>}
    {pending&&<>
      <PreviewRows data={pending.data}/>
      <p>Проверьте счёт, период и суммы. Предпросмотр действует 10 минут. Даты сохраняются на 12:00 по часовому поясу профиля.</p>
      <div className="history-tools">
        <button className="ghost-button" disabled={busy} onClick={()=>{setPending(undefined);setError("");}}>Отмена</button>
        <button className="primary-button" disabled={busy} onClick={()=>run("confirm")}>Подтвердить импорт</button>
      </div>
    </>}
    {error&&<p role="alert">{error}</p>}{status&&<p role="status">{status}</p>}
  </details>;
}

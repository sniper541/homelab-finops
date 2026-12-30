import { bearerHeader, browserCredentials } from "./nativeAuth";
import Administration from "./Administration";
import { useEffect, useRef, useState } from "react";
import { getAccessToken } from "./auth";
import { currencies } from "./domain";
import "./personal.css";

type Preferences = {display_name:string|null; timezone:string; base_currency?:string; contact_email?:string|null; version:string|null};
type Review = {pending:false} | {pending:true; request_id:string; created_at:string};
type Path = "preferences" | "deletion-request" | "deletion-request/cancel";

export async function personalApi<T>(path:Path, signal:AbortSignal, body?:object, key?:string):Promise<T> {
  const token=await getAccessToken();
  const response=await fetch((import.meta.env.VITE_API_BASE_URL ?? "/api")+"/me/"+path,{
    method:!body?"GET":path==="preferences"?"PUT":"POST", signal,
    credentials:browserCredentials(), cache:"no-store", redirect:"error",
    headers:{...bearerHeader(token), ...(body?{"Content-Type":"application/json"}:{}),
      ...(key?{"Idempotency-Key":key}:{})},
    body:body?JSON.stringify(body):undefined
  });
  if(response.status===409) throw new Error("Состояние изменилось. Загрузите настройки заново.");
  if(response.status===422) throw new Error("Проверьте данные профиля.");
  if(!response.ok || response.headers.get("content-type")?.split(";")[0]!=="application/json")
    throw new Error("Не удалось проверить результат. Обновите настройки.");
  return response.json();
}

export default function ProfileSettings({onRefresh}:{onRefresh:()=>void}) {
  const [pref,setPref]=useState<Preferences>();
  const [review,setReview]=useState<Review>();
  const [busy,setBusy]=useState(false);
  const [confirm,setConfirm]=useState(false);
  const [error,setError]=useState("");
  const [notice,setNotice]=useState("");
  const controller=useRef<AbortController|null>(null);
  const key=useRef("");
  useEffect(()=>()=>controller.current?.abort(),[]);
  async function run(action:"load"|"save"|"request"|"cancel") {
    if(controller.current)return;
    const c=new AbortController();
    controller.current=c;
    setBusy(true);setError("");setNotice("");
    try {
      if(action==="load") {
        const [p,r]=await Promise.all([personalApi<Preferences>("preferences",c.signal),
          personalApi<Review>("deletion-request",c.signal)]);
        if(!c.signal.aborted){setPref(p);setReview(r);setConfirm(false);key.current="";}
      } else if(action==="save" && pref) {
        const saved=await personalApi<Preferences>("preferences",c.signal,pref);
        if(!c.signal.aborted){setPref(saved);setNotice("Профиль сохранён.");onRefresh();}
      } else if(review && confirm) {
        const next=review.pending
          ? await personalApi<Review>("deletion-request/cancel",c.signal,{request_id:review.request_id})
          : await personalApi<Review>("deletion-request",c.signal,{confirm:true},key.current ||= crypto.randomUUID());
        if(!c.signal.aborted){
          setReview(next);setConfirm(false);key.current="";
          setNotice(next.pending?"Заявка зарегистрирована. Данные сохранены.":"Заявка отозвана.");
        }
      }
    } catch(e) {
      if(!c.signal.aborted)setError(e instanceof Error && !(e instanceof TypeError || e instanceof SyntaxError)
        ? e.message:"Проверьте соединение и обновите настройки.");
    } finally {controller.current=null;setBusy(false);}
  }
  return <section className="personal-data" aria-label="Настройки FinOps">
    <article>
      <h2>{pref?.display_name || "Профиль FinOps"}</h2>
      <p>Часовой пояс определяет границы календарных отчётов на сайте и в боте. Ввод операций остаётся по времени устройства.</p>
      {pref && <form className="account-link" onSubmit={e=>{e.preventDefault();void run("save");}}>
        <label>Имя в FinOps<input disabled={busy} maxLength={80} value={pref.display_name??""}
          onChange={e=>setPref({...pref,display_name:e.target.value})}/></label>
        <label>Контактная почта (необязательно)<input type="email" autoComplete="email" disabled={busy}
          maxLength={254} value={pref.contact_email??""}
          onChange={e=>setPref({...pref,contact_email:e.target.value||null})}/></label>
        <p>Для входа и восстановления пароля потребуется подтвердить почту.</p>
        <label>Часовой пояс<input required disabled={busy} list="profile-zones" maxLength={64} value={pref.timezone}
          onChange={e=>setPref({...pref,timezone:e.target.value})}/></label>
        <datalist id="profile-zones">{["UTC",...zones()].map(zone=><option key={zone} value={zone}/>)}</datalist>
        <label>Валюта общей оценки<select disabled={busy} value={pref.base_currency??"RUB"}
          onChange={e=>setPref({...pref,base_currency:e.target.value})}>
          {currencies.map(currency=><option key={currency}>{currency}</option>)}
        </select></label>
        <button className="primary-button" disabled={busy}>Сохранить профиль</button>
      </form>}
      <button className="ghost-button" disabled={busy} onClick={()=>run("load")}>{pref?"Загрузить заново":"Открыть настройки"}</button>
      <Administration/>
    </article>
    <article>
      <h2>Удаление данных</h2>
      <p>Заявку рассматривают вручную. Она не удаляет данные автоматически. До рассмотрения её можно отозвать. Сначала сохраните копию через «Скачать JSON».</p>
      {!review?<p>Откройте настройки, чтобы проверить статус заявки.</p>:<>
        <p>{review.pending?"Ожидает рассмотрения с "+new Date(review.created_at).toLocaleString("ru-RU"):"Активной заявки нет."}</p>
        {confirm?<><p>{review.pending?"Отозвать заявку?":"Отправить заявку на удаление данных FinOps?"}</p>
          <button className="ghost-button" disabled={busy} onClick={()=>setConfirm(false)}>Назад</button>
          <button className="ghost-button" disabled={busy} onClick={()=>run(review.pending?"cancel":"request")}>Подтвердить</button>
        </>:<button className="ghost-button" disabled={busy} onClick={()=>setConfirm(true)}>
          {review.pending?"Отозвать заявку":"Запросить удаление"}</button>}
      </>}
    </article>
    {error && <p role="alert">{error}</p>}{notice && <p role="status">{notice}</p>}
  </section>;
}

function zones():string[] {
  const intl=Intl as typeof Intl & {supportedValuesOf?:(key:string)=>string[]};
  return intl.supportedValuesOf?.("timeZone")??["Europe/Moscow",Intl.DateTimeFormat().resolvedOptions().timeZone];
}

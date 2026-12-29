import Controls from "./Controls";
import {useEffect,useRef,useState} from "react";
import {keycloak, logout} from "./auth";
import {nativeMode} from "./nativeAuth";
import {ledgerRequest} from "./Wallets";

type Counts={users:number;enabled:number;new_7d:number;transactions:number;dau:number;wau:number;mau:number;
  registrations_utc:{day:string;count:number}[]};
type AuditItem={event_id:number;actor_id:number|null;action:string;occurred_at:string;result:string};
type AuditPage={items:AuditItem[];limit:number;before_id:number|null;next_before_id:number|null;has_more:boolean};
type IntegrationStatus={monitoring:"available"|"partial";api:"healthy"|"down"|"unknown";telegram_bot:"healthy"|"down"|"unknown";telegram_bot_requests_5m:number|null;postgresql:"healthy"|"down"|"unknown";api_5xx_5m:number|null};

export function Counters({data}:{data:Counts}) {
  return <section aria-label="Статистика FinOps">
    <h3>Сводка FinOps</h3>
    <dl>
      <dt>Всего профилей</dt><dd>{data.users}</dd>
      <dt>Включённые профили</dt><dd>{data.enabled}</dd>
      <dt>Новые за 7 дней</dt><dd>{data.new_7d}</dd>
      <dt>Операции вне корзины</dt><dd>{data.transactions}</dd>
      <dt>Активные за 24 часа</dt><dd>{data.dau}</dd>
      <dt>Активные за 7 дней</dt><dd>{data.wau}</dd>
      <dt>Активные за 30 дней</dt><dd>{data.mau}</dd>
    </dl>
    <h4>Дни с регистрациями за 30 дней · UTC</h4>
    {data.registrations_utc.map(r=><p key={r.day}>{r.day} · {r.count}</p>)}
  </section>;
}

function InfrastructureLinks(){
  const services=[
    {label:"Grafana",href:"https://grafana.sniper541.com/"},
    {label:"Argo CD",href:"https://argocd.sniper541.com/"},

  ];
  return <section aria-label="Инфраструктурные сервисы">
    <h3>Инфраструктурные сервисы</h3>
    <p>Каждый сервис использует собственную авторизацию.</p>
    <ul>{services.map(service=><li key={service.href}>
      <a href={service.href} target="_blank" rel="noopener noreferrer">{service.label}</a>
    </li>)}</ul>
  </section>;
}

function stateLabel(value:IntegrationStatus["api"]){
  return value==="healthy"?"В норме":value==="down"?"Недоступен":"Нет данных";
}

export function IntegrationPanel({data}:{data:IntegrationStatus}){
  return <section aria-label="Состояние интеграций">
    <h3>Состояние интеграций</h3>
    <p>Мониторинг: {data.monitoring==="available"?"доступен":"частично недоступен"}</p>
    <p>API: {stateLabel(data.api)}</p>
    <p>Telegram Bot: {stateLabel(data.telegram_bot)}</p>
    <p>Обращения Telegram Bot за 5 минут: {data.telegram_bot_requests_5m===null?"нет данных":data.telegram_bot_requests_5m}</p>
    <p>PostgreSQL: {stateLabel(data.postgresql)}</p>
    <p>Ошибки API за 5 минут: {data.api_5xx_5m===null?"нет данных":data.api_5xx_5m}</p>
  </section>;
}

export default function Administration(){
  const [code,show]=useState("");
  const [counts,setCounts]=useState<Counts>();
  const [audit,setAudit]=useState<AuditPage>();
  const [health,setHealth]=useState<IntegrationStatus>();
  const [failed,fail]=useState(false);
  const [codeRequired,setCodeRequired]=useState(true);
  const [verified,verify]=useState<boolean>();
  const [nativeOwner,setNativeOwner]=useState(false);
  const owner=nativeMode ? nativeOwner : keycloak.hasResourceRole?.("finops-owner","finops-api");
  const [busy,wait]=useState(false);
  const pending=useRef<AbortController | null>(null);
  useEffect(()=>()=>pending.current?.abort(),[]);
  useEffect(()=>{
    if(!code&&!counts&&!audit&&!health&&verified===undefined)return;
    const hide=()=>{show("");setCounts(undefined);setAudit(undefined);setHealth(undefined);setNativeOwner(false);verify(undefined)};
    const timer=setTimeout(hide,120000);
    window.addEventListener("pagehide",hide);
    return ()=>{clearTimeout(timer);window.removeEventListener("pagehide",hide)};
  },[code,counts,audit,health,verified]);
  async function request(target:"pair"|"summary"|"audit"|"session-check"|"status",beforeId?:number){
    const controller=new AbortController();
    pending.current=controller;
    wait(true);fail(false);verify(undefined);
    try {
      const path="/admin/"+target+(target==="audit"?`?limit=50${beforeId?`&before_id=${beforeId}`:""}`:"");
      const result=await ledgerRequest(path,{signal:controller.signal});
      if(controller.signal.aborted)return;
      if(target==="session-check"){
        const passwordOnly=result.code_required===false;
        setNativeOwner(result.owner===true);
        setCodeRequired(!passwordOnly);
        verify(passwordOnly?result.recent_password===true:result.recent_mfa===true);
      }
      else if(target==="summary")setCounts(result);
      else if(target==="audit")setAudit(result);
      else if(target==="status")setHealth(result);
      else if(typeof result.code==="string" && /^[0-9a-f]{64}$/.test(result.code))show(result.code);
      else fail(true);
    } catch { if(!controller.signal.aborted)fail(true) }
    finally { if(!controller.signal.aborted)wait(false) }
  }
  return <details onToggle={e=>{
    if(!e.currentTarget.open){pending.current?.abort();wait(false);show("");setCounts(undefined);setAudit(undefined);setHealth(undefined);setNativeOwner(false);verify(undefined);fail(false)}
    else void request("session-check");
  }}>
    <summary>Проверка привязки</summary>
    <p>Код относится к текущему профилю FinOps и связанному Telegram. Он не даёт прав доступа. Не отправляйте его в чат.</p>
    {code||counts||audit||health?<button type="button" className="ghost-button" onClick={()=>{show("");setCounts(undefined);setAudit(undefined);setHealth(undefined)}}>Скрыть</button>:<>
      <button type="button" disabled={busy} className="ghost-button" onClick={()=>request("pair")}>Показать код пары</button>
      <p>{codeRequired
        ?"Для нового подтверждения войдите с паролем и одноразовым кодом."
        :"Для нового подтверждения войдите со своим паролем."}</p>
      <button type="button" className="ghost-button" onClick={()=>{
        fail(false);
        if(nativeMode){
          void logout().then(()=>window.location.replace("/native-login")).catch(()=>fail(true));
          return;
        }
        const stepUp=codeRequired?{acr:{values:["2"],essential:true}}:{};
        void keycloak.login({prompt:"login",maxAge:0,...stepUp}).catch(()=>fail(true));
      }}>{codeRequired?"Войти с подтверждением MFA":"Повторно войти по паролю"}</button>
      <button type="button" disabled={busy} className="ghost-button" onClick={()=>request("session-check")}>Проверить текущий вход</button>
      {verified!==undefined && <p role="status">{verified
        ?"Свежий вход подтверждён. Права доступа проверяются отдельно."
        :codeRequired?"Для административного доступа нужен свежий вход с паролем и одноразовым кодом."
        :"Для административного доступа нужен свежий вход с паролем."}</p>}
      {owner && <><button type="button" className="ghost-button"
        disabled={busy} onClick={()=>request("summary")}>Открыть сводку</button><button type="button" className="ghost-button"
        disabled={busy} onClick={()=>request("audit")}>Открыть журнал аудита</button><button type="button" className="ghost-button"
        disabled={busy} onClick={()=>request("status")}>Открыть состояние интеграций</button></>}
    </>}
    {owner && <InfrastructureLinks/>}
    {verified===true && <Controls/>}
    {code && <p>Код скроется через две минуты.<br/><code style={{overflowWrap:"anywhere",userSelect:"all"}}>{code}</code></p>}
    {counts && <Counters data={counts}/>}
    {health && <IntegrationPanel data={health}/>}
    {audit && <section aria-label="Журнал аудита">
      <h3>Журнал аудита</h3>
      <p>Показаны только тип события, результат и внутренний номер профиля. Идентификаторы запросов и финансовые данные не выводятся.</p>
      {audit.items.length===0 ? <p>Записей пока нет.</p> : audit.items.map(item=><p key={item.event_id}>
        {new Date(item.occurred_at).toISOString()} · {item.action} · {item.result} · профиль {item.actor_id ?? "система"}
      </p>)}
      <button type="button" className="ghost-button" disabled={busy||audit.before_id===null}
        onClick={()=>request("audit")}>Сначала</button>
      <button type="button" className="ghost-button" disabled={busy||!audit.has_more||audit.next_before_id===null}
        onClick={()=>audit.next_before_id!==null&&request("audit",audit.next_before_id)}>Дальше</button>
    </section>}
    {failed && <p role="alert">Доступ не подтверждён. Проверьте привязку Telegram и сеанс входа.</p>}
  </details>;
}

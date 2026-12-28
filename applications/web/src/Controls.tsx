import {useEffect,useRef,useState} from "react";
import {ledgerRequest} from "./Wallets";

type Profile={id:number;role:string;active:boolean;linked:boolean;self:boolean};
type Panel={role:string;profiles:Profile[];more:boolean;registration:boolean;message:string;version:number;
  backup?:{checked:string;restored:boolean}};
const labels={block:"Заблокировать",unblock:"Разблокировать",admin:"Назначить Admin",
  support:"Назначить Support",user:"Снять роль",open:"Открыть регистрацию",
  close:"Закрыть регистрацию",publish:"Опубликовать",withdraw:"Отозвать объявление"};
type Operation={action:keyof typeof labels;target?:number;message:string;version:number;proof?:string};
const path="/admin/controls";

export function Announcement(){
  const [message,set]=useState("");
  useEffect(()=>{
    const controller=new AbortController();
    const update=()=>ledgerRequest("/announcement",{signal:controller.signal})
      .then(data=>set(data.message)).catch(()=>set(""));
    void update();
    const timer=setInterval(update,60000);
    return ()=>{clearInterval(timer);controller.abort()};
  },[]);
  return message?<aside role="status" style={{overflowWrap:"anywhere"}}><strong>Объявление FinOps</strong><p>{message}</p></aside>:null;
}

export function BackupStatus({backup}:{backup:Panel["backup"]}){
  return <section><h4>Проверка резервных копий</h4>
    <p>Backup.ps1 · PostgreSQL · FinOps и Keycloak</p>
    <p>{backup?(backup.restored?"Восстановление проверено":"Ошибка восстановления")+" · "+
      new Date(backup.checked).toLocaleString():"Нет данных"}</p>
    <small>Последний переданный результат. Новые проверки регистрируются отдельно.</small>
  </section>;
}

export default function Controls(){
  const [panel,set]=useState<Panel>();
  const [pending,prepare]=useState<Operation>();
  const [query,search]=useState("");
  const [message,edit]=useState("");
  const [busy,wait]=useState(false);
  const [status,tell]=useState("");
  const request=useRef<AbortController|null>(null);
  function hide(){
    request.current?.abort();set(undefined);prepare(undefined);edit("");search("");tell("");wait(false);
  }
  useEffect(()=>{
    const timer=setTimeout(hide,120000);
    window.addEventListener("pagehide",hide);
    return ()=>{clearTimeout(timer);window.removeEventListener("pagehide",hide);request.current?.abort()};
  },[panel]);
  async function run(operation?:Operation,filter=""){
    if(busy)return;
    const controller=new AbortController();
    request.current=controller;
    const signal=controller.signal;
    wait(true);tell("");
    let applied=false;
    try{
      if(operation){
        const result=await ledgerRequest(path,{method:"POST",signal,headers:{"Content-Type":"application/json"},body:JSON.stringify(operation)});
        if(signal.aborted)return;
        if(!operation.proof && result.proof){prepare({...operation,proof:result.proof});return}
        if(result.applied!==true)throw Error();
        applied=true;prepare(undefined);edit("");search("");
      }
      const data=await ledgerRequest(path+filter,{signal});
      if(!signal.aborted){set(data);if(applied)tell("Изменения сохранены")}
    }catch{
      if(!signal.aborted){hide();tell(applied?"Сохранено. Обновите список.":"Проверьте права, свежий вход MFA и текущее состояние перед повтором.")}
    }finally{if(!signal.aborted)wait(false)}
  }
  function button(action:Operation["action"],target?:number){
    return <button type="button" className="ghost-button" disabled={busy || (action==="publish"&&!message.trim())}
      onClick={()=>run({action,target,version:panel!.version,message:action==="publish"?message.trim():""})}>{labels[action]}</button>;
  }
  const owner=panel?.role==="owner";
  return <section aria-label="Управление FinOps">
    {!panel?<button type="button" className="ghost-button" disabled={busy} onClick={()=>run()}>Управление доступом</button>:<>
      <h3>Управление FinOps · {panel.role}</h3>
      <button type="button" className="ghost-button" onClick={hide}>Закрыть панель</button>
      {pending?<div role="group" aria-label="Подтверждение">
        <p>{labels[pending.action]} {pending.target?"· профиль №"+pending.target:""}?</p>
        {pending.message&&<p style={{overflowWrap:"anywhere"}}>{pending.message}</p>}
        <p>Подтверждение действует 60 секунд.</p>
        <button type="button" disabled={busy} className="primary-button" onClick={()=>run(pending)}>Подтвердить</button>
        <button type="button" disabled={busy} className="ghost-button" onClick={()=>prepare(undefined)}>Отмена</button>
      </div>:<>
        <h4>Профили</h4>
        <label>Внутренний номер <input inputMode="numeric" value={query} onChange={e=>search(e.target.value)}/></label>
        <button type="button" disabled={busy||!/^\d{1,15}$/.test(query)||Number(query)<1} className="ghost-button" onClick={()=>run(undefined,"?profile="+query)}>Найти</button>
        {panel.role!=="support"&&<button type="button" className="ghost-button" disabled={busy} onClick={()=>{search("");void run()}}>С начала</button>}
        {!panel.profiles.length&&<p>Нет профилей для отображения.</p>}
        {panel.profiles.map(p=><article key={p.id}>
          <p>№{p.id} · {p.role} · {p.active?"Активен":"Заблокирован"} {p.self?"· вы":""}</p>
          {!p.self&&(owner||(panel.role==="admin"&&p.role==="user"))&&button(p.active?"block":"unblock",p.id)}
          {!p.self&&owner&&<>
            {p.active&&p.linked&&p.role!=="admin"&&button("admin",p.id)}
            {p.active&&p.linked&&p.role!=="support"&&button("support",p.id)}
            {p.role!=="user"&&button("user",p.id)}
          </>}
        </article>)}
        {panel.more&&<button type="button" className="ghost-button" disabled={busy} onClick={()=>run(undefined,"?after="+panel.profiles.at(-1)?.id)}>Дальше</button>}
        {owner&&<>
          <h4>Новые профили FinOps</h4>
          <p>Регистрация {panel.registration?"открыта":"закрыта"}. Вход существующих пользователей сохраняется.</p>
          {button(panel.registration?"close":"open")}
          <h4>Объявление на сайте</h4>
          {panel.message&&<><p style={{overflowWrap:"anywhere"}}>{panel.message}</p>{button("withdraw")}</>}
          <label>Новый текст <textarea maxLength={500} value={message} onChange={e=>edit(e.target.value)}/></label>
          {button("publish")}
          <BackupStatus backup={panel.backup}/>
        </>}
      </>}
    </>}
    {status&&<p role="status">{status}</p>}
  </section>;
}

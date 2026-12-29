import {expect,it,vi} from "vitest";
import {renderToStaticMarkup} from "react-dom/server";
const auth=vi.hoisted(()=>({hasResourceRole:vi.fn(()=>false),login:vi.fn()}));
vi.mock("./auth",()=>({keycloak:{hasResourceRole:auth.hasResourceRole,login:auth.login}}));
import Administration,{Counters,IntegrationPanel} from "./Administration";

it("hides admin actions and does not render a pair by default",()=>{
  const html=renderToStaticMarkup(<Administration/>);
  expect(html).toContain("Показать код пары");
  expect(html).toContain("Войти с подтверждением MFA");
  expect(html).toContain("Проверить текущий вход");
  expect(html).not.toContain("Открыть сводку");
  expect(html).not.toContain("Открыть журнал аудита");
  expect(html).not.toContain("Открыть состояние интеграций");
  expect(html).not.toContain("Инфраструктурные сервисы");
  expect(html).not.toContain("<code");
});

it("shows infrastructure links only in the Owner section and keeps each service authorization separate",()=>{
  auth.hasResourceRole.mockReturnValue(true);
  const html=renderToStaticMarkup(<Administration/>);
  expect(html).toContain("Инфраструктурные сервисы");
  expect(html).toContain("Открыть состояние интеграций");
  expect(html).toContain("https://grafana.sniper541.com/");
  expect(html).not.toContain("https://vault.sniper541.com/");
  expect(html).toContain('target="_blank" rel="noopener noreferrer"');
  auth.hasResourceRole.mockReturnValue(false);
});

it("distinguishes enabled profiles from recent sign-ins and displays no ledger",()=>{
  const data={users:5,enabled:4,new_7d:1,transactions:17,dau:3,wau:4,mau:5,registrations_utc:[{day:"2026-01-03",count:1}],name:"Private"};
  const html=renderToStaticMarkup(<Counters data={data}/>);
  expect(html).toContain("Включённые профили");
  expect(html).toContain("2026-01-03");
  expect(html).not.toContain("Private");
});

it("shows only aggregate Telegram Bot activity",()=>{
  const html=renderToStaticMarkup(<IntegrationPanel data={{monitoring:"available",api:"healthy",telegram_bot:"healthy",telegram_bot_requests_5m:8,postgresql:"healthy",api_5xx_5m:0}}/>);
  expect(html).toContain("Обращения Telegram Bot за 5 минут: 8");
});

import {BackupStatus} from "./Controls";
it("distinguishes missing and failed backup checks from verified restores",()=>{
  expect(renderToStaticMarkup(<BackupStatus backup={undefined}/>)).toContain("Нет данных");
  for(const restored of [false,true]){
    const backup={checked:"2026-12-28T00:00:00Z",restored};
    expect(renderToStaticMarkup(<BackupStatus backup={backup}/>)).toContain(restored?"Восстановление проверено":"Ошибка восстановления");
  }
});

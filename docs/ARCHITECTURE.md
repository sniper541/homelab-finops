# Архитектура

Homelab FinOps работает на одном узле K3s. Web и API имеют по две реплики, бот и PostgreSQL — по одной. Локальные тома и узел составляют единую точку отказа.

## Сервисы и наблюдаемость

```mermaid
flowchart LR
    WebClient["Браузер и Telegram Mini App"] --> Ingress["Traefik · TLS"]
    Ingress --> Web["React · Nginx"]
    Ingress --> API["FastAPI · Uvicorn"]
    Bot["Telegram poller"] --> Worker["HTTPS Worker"]
    Worker --> Telegram["Telegram"]
    Bot --> API
    API --> K3s["Kubernetes TokenReview"]
    API --> DB[("PostgreSQL 16")]
    API --> CBR["Курсы ЦБ"]
    Prom["Prometheus"] --> API
    Prom --> Bot
    Prom --> Exporters["Node и PostgreSQL exporters"]
    Prom --> Alerts["Alertmanager"]
    API --> Alloy["Alloy"]
    Bot --> Alloy
    Alloy --> Loki["Loki"]
    Grafana --> Prom
    Grafana --> Loki
```

Alloy принимает только согласованные поля JSON из логов FinOps. Loki хранит их до 24 часов на временном томе. Уведомления в Telegram требуют отдельного назначения. [Проверки наблюдаемости](../infrastructure/observability/VALIDATION.md).

## Авторизация

```mermaid
flowchart TD
    Web["Web"] --> Native["Проверка почты и пароля"]
    Native -->|Владелец| TOTP["Промежуточная Cookie и подтверждение TOTP"]
    Native -->|Обычный профиль| Session
    Web --> OIDC["Telegram OIDC"]
    Mini["Mini App"] --> Init["Проверка Telegram initData"]
    Bot["Bot"] --> Kube["Pod-bound токен и TokenReview"]
    TOTP --> Session["Нативная Web-сессия"]
    OIDC --> Session
    Init --> MiniSession["Отдельная Mini App-сессия"]
    Session --> Profile["Активный профиль"]
    MiniSession --> Profile
    Kube --> Profile
    Profile --> Ledger["Операции профиля · RLS"]
    Session --> Owner["Роль Owner, привязка Telegram, PIN и свежая MFA"]
```

Обычный профиль с подтверждённым email получает Web-сессию после проверки пароля. Если владельцу нужен TOTP, API выдаёт промежуточную Cookie на три минуты и создаёт семидневную Web-сессию после ввода кода. Роль владельца API проверяет по привязке к профилю. По выбору пользователя отдельная Cookie хранит подтверждение для этого браузера до исходного срока. При повторном входе API проверяет пароль, привязку к профилю и актуальным данным пароля и TOTP. Обычный выход отзывает только Web-сессию. Для «Сводки» время с момента входа с MFA ограничено пятью минутами. [Приёмка релиза](RELEASE_READINESS.md). Нативные и Mini App-сессии используют разные Cookie. Telegram OIDC применяет серверный обмен и проверку подписи. Действующий бот получает отдельный подовый токен с audience `finops-bot-api`. Код привязки соединяет два подтверждения и сохраняет существующий профиль.

## Данные

Схема показывает связи основных сущностей. Источник ограничений и истории — миграции Alembic.

```mermaid
erDiagram
    users ||--o{ wallets : owns
    users ||--o{ categories : owns
    users ||--o{ transactions : owns
    categories ||--o{ transactions : classifies
    wallets o|--o{ transactions : records
    users ||--o{ transfers : owns
    wallets ||--o{ transfers : source
    wallets ||--o{ transfers : destination
    transactions ||--o{ transaction_tags : uses
    tags ||--o{ transaction_tags : groups
    users ||--o{ monthly_budgets : sets
    users ||--o{ savings_goals : sets
    users ||--o{ recurring_rules : sets
    recurring_rules ||--o{ recurring_reminders : issues
    users ||--o| native_auth_credentials : enrolls
    native_auth_credentials ||--o| native_auth_totp : confirms
    users ||--o{ native_auth_sessions : starts
    users ||--o{ miniapp_sessions : starts
```

Подписка хранит следующую локальную дату и календарный якорь. Подтверждение блокирует правило в одной транзакции с созданием проводки и сдвигом срока. Уникальность правила и срока защищает от дублей. PostgreSQL фиксирует выдачу напоминания перед отправкой. При неопределённом результате доставки повторная отправка пропускается.

## CI, GitOps и резервное копирование

```mermaid
flowchart LR
    Source["main"] --> CI["GitHub Actions · тесты и сборки"]
    CI --> Registry["GHCR · образы"]
    Registry --> Checks["Trivy и SBOM по digest API"]
    Registry --> K3s
    Checks --> Manifests["Коммит ссылки на образ в манифест"]
    Manifests --> Argo["Argo CD"]
    Argo --> K3s
```

```mermaid
flowchart LR
    DB["PostgreSQL · логический снимок"] --> Backup["Проверенное поколение на диске Windows"]
    Grafana["Grafana · онлайн-копия SQLite"] --> Backup
    GitOps["GitOps · разрешённые манифесты"] --> Backup
    Credentials["Согласованные Kubernetes Secrets"] --> DPAPI["Отдельный DPAPI-архив"]
    Backup --> Restore["Изолированное восстановление"]
    DPAPI --> Restore
```

GitOps фиксирует digest API из сборки. Образы Web и Bot используют теги коммитов. Argo CD применяет манифесты приложений. PostgreSQL, Traefik и отдельные компоненты платформы сверяются отдельно. [Порядок выпуска](RUNBOOK.md) · [Восстановление](BACKUP_RESTORE.md).

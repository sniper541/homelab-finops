# Архитектура
```mermaid
flowchart LR
 Browser --> Traefik --> Web
 Browser --> Keycloak
 Traefik --> API
 Bot --> API
 Bot --> Proxy --> Telegram
 API --> PostgreSQL
 Keycloak --> PostgreSQL
 API --> Kafka --> Consumer --> PostgreSQL
 Injector --> Vault --> PostgreSQL
 Actions --> GHCR
 Actions --> Git --> ArgoCD --> K3s
 Grafana --> Prometheus --> Exporters
 Prometheus --> Alertmanager
```
SPA обращается к отдельному API. Один K3s и локальные PV образуют единую точку отказа. PostgreSQL и Keycloak не числились среди девяти Applications на старте этапа.

## Подписки

Расписание хранит следующую локальную дату и календарный якорь. Подтверждение из Web и Telegram блокирует правило в одной транзакции с созданием проводки и сдвигом срока. Уникальность правила и срока защищает от дублей. Единственный poller бота запрашивает напоминания. PostgreSQL фиксирует каждую выдачу до отправки, поэтому при потере ответа бот пропускает повтор отправки.

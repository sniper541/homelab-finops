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

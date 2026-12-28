# Homelab FinOps — инструкции для агентов

Проект личных финансов и учебная эксплуатация single-node K3s. Перед работой перечитай этот файл, документацию компонента, последние коммиты и локальный diff. Снимок ниже устаревает. Всегда заново проверяй состояние.

## Границы изменений

- В рамках этапов 19–32 разрешены commits, push через утверждённый workflow и штатный rollout GitOps. Отдельно согласуй изменение SSH-доступа, ресурсов VM, сетей, VPN, перезагрузку и операции с данными. Не создавай финансовых операций для проверки.
- Сохраняй чужую работу. Проверь `git status -sb`, `git diff --stat`, `git diff --cached --stat` и `git log -8 --oneline`. Не используй reset, clean, force push, удаление ключей, секретов, PVC/PV, БД или пересоздание кластера. Не меняй alembic_version вручную.
- Не печатай окружение, содержимое Secret, токены, значения Vault, приватные ключи, пароли, финансовые записи или полные логи. Извлекай только безопасные поля и агрегаты. Для интерактивного входа передай управление владельцу.
- Новые секреты храни в Vault. Используй отдельные ServiceAccount, роли Kubernetes auth с ограничениями namespace и audience, узкие политики и ротацию. Не подставляй bootstrap-учётные данные при отказе инъекции.
- Для интерфейсов используй Keycloak realm finops, OIDC, точные URI, PKCE S256 при поддержке, минимальные роли, проверку logout и отказа в доступе. Не ослабляй TLS, авторизацию, Trivy или Security CI.

## Карта проекта

- `applications/web` — React, TypeScript, Vite, Nginx. Вход через Keycloak, запросы к API с Bearer. `applications/nginx` — отдельный сервис.
- `applications/backend` — FastAPI/Uvicorn, пользователи, категории, операции и отчёты. JWT RS256, issuer, audience, sub. PostgreSQL 16, Alembic, Kafka producer. Бот имеет отдельную границу авторизации.
- `applications/bot` — Telegram, service account Keycloak и Cloudflare Worker. `applications/kafka-consumer` — группа finops-analytics, topic transactions, дедупликация по event_id в PostgreSQL перед commit offset.
- `applications/keycloak` — тема, скрипты realm, smoke tests. Проверь SECURITY-STATUS.md и фактический образ перед сборкой. См. также SSO-AUDIT.md, docs/ и DESIGN.md.
- `infrastructure/` — argocd, cert-manager, postgres, keycloak, kafka (Strimzi), kafka-ui (Kafbat), kafka-consumer, vault и observability. Traefik принимает Ingress. Vault Raft и PostgreSQL зависят от локального диска.
- `infrastructure/observability` — Helm values, Kustomize, мониторы, алерты, шесть дашбордов. Обязательно прочитай README.md и VALIDATION.md. Меняй генератор build_dashboards.py и проверяй diff JSON. Не запускай configure_*.py, snapshot.py и rotate_audit.py как безобидные проверки. Для проверки метаданных активного аудита разрешён только rotate_audit.py --check.

## Изменения и поставка

Работай в отдельной ветке от проверенной main. Сверяй пути с .github/workflows и infrastructure/argocd. Подготовь минимальный diff, тесты, оценку RAM/CPU и I/O, план возврата и документацию. После согласования публикации CI собирает образы, проверяет их Trivy, публикует в GHCR и обновляет ссылки в манифестах согласно workflow. Проверяй итоговый SHA, включая автоматический коммит, и оба статуса Argo CD. Не все ресурсы обслуживает Argo CD. Application vault охватывает только manifests, а наличие YAML приложения в Git не гарантирует его установки.

Для новых сервисов нужны GitOps, Vault, SSO для поддерживаемых UI, TLS, requests/limits, пробы по смыслу, метрики, алерты, CI и security checks. Не открывай внутренние порты. Для возврата подготовь revert через Git, отдельно оцени совместимость схемы и наличие проверенной внешней копии. Не откатывай БД автоматически.

## Проверки в изолированной среде

- Backend из applications/backend с зависимостями CI и тестовой БД — `pytest -v`. Проверяй auth, tenant isolation, metrics и замену credentials.
- Bot из applications/bot — `python -m compileall -q app` и `python -m unittest discover -s tests -v`.
- Web из applications/web — `npm ci`, `npm test`, `npm run build`.
- Consumer из корня — `python -m py_compile applications/kafka-consumer/consumer.py`. Этого недостаточно для проверки повторов. В тестовом окружении проверь дубликат, сбой БД и повтор чтения той же партиции.
- Keycloak — тесты applications/keycloak/tests, сборка и изолированный smoke по keycloak-ci.yaml. Сверяй блокирующие проверки в security.yaml, включая Gitleaks и Trivy.

## Диагностика

Используй утверждённый kubeconfig владельца явно через `kubectl --kubeconfig="$HOME/.kube/config"`. Проверь контекст и время UTC. Начни с uptime, free, df -h, df -i, vmstat, iostat -xz, pidstat, /proc/pressure, failed units и фильтрованных событий ядра. Затем nodes, top, pods, workloads, события, EndpointSlice с ready=true, PVC, Ingress, Certificate и applications во всех namespace. Сопоставь Git revision и состояние Synced/Healthy.

При 503 сравни /health/live и /health/ready обеих реплик, наличие vault-agent-init, статуса injected и mounts без чтения файлов. Проверь seal, injector, DNS и права роли. Не запускай массовый рестарт. Для PostgreSQL используй read-only транзакции и системные каталоги. Для Kafka сверяй offset отдельно по партициям, -1 означает отсутствие commit в наблюдавшихся пустых партициях. Для Prometheus запускай `python3 infrastructure/observability/check_dashboards.py "$PROMETHEUS_URL"` с внутренним URL. Проверяй также готовность сервиса, реальные страницы, доступность данных и доставку уведомлений.

## Снимок 26.12.2026, main 748c235

4 vCPU, около 8 GiB, один узел, local-path, один брокер RF=1. API, bot и Kafka UI запущены без ожидаемой инъекции. API и Kafka UI отвечают 503. Проверить заново перед восстановлением. Таблица processed_kafka_events совпала с ревизией 0f1f327441cb. Были сильные задержки диска при старте. Alertmanager имеет только null receiver. Проверить резервные копии и ротацию аудита. До стабилизации не расширять стек наблюдаемости. Не считать прошлый успешный прогон подтверждением текущей готовности.

Начинай с docs/PROJECT_STATUS.md и docs/ROADMAP.md. Обновляй статус и журнал после каждой поставки. Не назначай Owner, не открывай массовую регистрацию, не меняй DNS и не передавай данные сторонним сервисам без согласования. Перед существенными изменениями PostgreSQL нужна проверенная копия.

## Актуализация 26.12.2026 после переноса
VM на NVMe, 16 ГиБ, 4 vCPU. Подтверждена инъекция Vault. На 19:42 UTC бот Degraded из-за таймаута внешнего SSH-прокси. Кабинет доступен. Для новых Web-операций использовать POST /entries и UUID Idempotency-Key. До разделения сводки по валютам разрешены только RUB. Не откатывать API ниже a4981dc из-за корзины.

27.12.2026. Для Telegram актуален applications/bot/README.md. Внешний Worker, один poller. Не возвращать SSH. Основной Vault vault-shamir-0, 2.0.4. Старые transit-инструкции не применять. Не трогать unseal, recovery и сохранённый диск.

## Session context and token efficiency

- At session start, read this file and `docs/PROJECT_STATUS.md`; identify the first unfinished ROADMAP stage and read its requirements. Check Git status and relevant recent commits. Inspect DECISIONS and KNOWN_ISSUES only where relevant, then verify only the components needed for the task.
- Use the configured remote MCP **`serena-finops`** for semantic navigation when available. Do not substitute the local Serena project. If it returns `Transport closed`, continue with targeted SSH commands.
- For supported Linux commands, prepend `export PATH="$HOME/.local/bin:$PATH"` and use `$HOME/.local/bin/rtk`. Use `rg` for narrow text searches. Use Context7 only when current external library documentation is needed. Keep useful errors visible.
- Prefer targeted reads and searches. Do not rescan the repository or reread unchanged files without a reason. Exclude dependencies, generated output, caches and build artifacts; bound log and command output without suppressing failures.
- Keep `docs/PROJECT_STATUS.md` as the concise continuation point: current stage, completed work, remaining tasks, next concrete task, latest checks and blockers. Do not create a duplicate state file or repeat ROADMAP, DECISIONS or KNOWN_ISSUES. Archive substantial historical detail rather than growing the status indefinitely.
- Update project memory after significant changes and when stopping. Update ROADMAP only when stage status changes, DECISIONS for architecture choices, and KNOWN_ISSUES when an issue is found or resolved.
- Preserve the approved architecture and security boundaries. Continue authorized work autonomously, but do not cross a real approval boundary or start a later ROADMAP stage before its prerequisites are complete.

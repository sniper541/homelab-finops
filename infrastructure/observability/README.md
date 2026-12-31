# FinOps Platform observability

Grafana is a standalone ArgoCD application at https://grafana.sniper541.com.
The maintained `grafana-community/grafana` chart is pinned to 13.2.7,
Grafana to 13.2.3. Prometheus remains in kube-prometheus-stack 91.9.0.
Persistent resources are reconciled from this directory and the ArgoCD
application manifests in `../argocd`.

## Authentication and secret rotation

Grafana uses local form login. The owner verified a separate local administrator,
organization permissions and dashboard access before OAuth removal.
HTTP Basic, anonymous access and automatic initial admin creation stay disabled.

Grafana reads only secret-key from monitoring/finops-grafana-credentials
via /etc/finops/credentials. Preserve that key and the PVC together.
The obsolete OAuth client key can be removed separately after cutover.
Rollback before key retirement requires the previous chart values and client.

The PostgreSQL exporter reads the password file from the read-only mount of
`monitoring/finops-postgres-exporter-credentials`. Its ServiceAccount is
`postgres-exporter` in `monitoring`. Rotate the monitoring password in
PostgreSQL and Kubernetes together, then restart the exporter. The former
Vault path `finops/data/postgres-exporter` is retained during migration for rollback.

`configure_access.py` documents the original Vault-based operator reconciliation.
It needs authenticated, in-memory Keycloak/Vault callables and a local PostgreSQL
admin connection. Repeated execution preserves the existing keys in Vault.

The PostgreSQL `finops_monitor` role is limited to `pg_monitor`, five connections,
and a ten-second statement timeout. The exporter does not collect SQL statements.

## Metrics and dashboards

API metrics use a separate internal listener on port 9001. The public Service
still exposes only the existing API port. HTTP labels contain route templates,
bounded methods and status codes, never raw URLs, user IDs or request bodies.
Health probes are excluded. One uvicorn process runs per pod; a future
multi-worker configuration must use Prometheus multiprocess collectors.

Traefik's existing Prometheus endpoint covers edge traffic, so no additional
Nginx exporter is installed.

Дашборды распределены по папкам «Система», «FinOps» и «TeamCity». Домашний
дашборд — обзор платформы. В «Системе» находятся VM, Kubernetes и шлюз
Traefik с фильтром по сервисам. «FinOps» содержит API, веб, Telegram,
PostgreSQL, резервное копирование и обезличенные журналы. «TeamCity»
показывает готовность сервера, агента, PostgreSQL и BuildKit, потребление
CPU/RAM и перезапуски. Панели подписаны по-русски.

Панель шлюза охватывает маршруты Argo CD, Dacha, FinOps, Grafana,
Site Scripts, Sniper Hub, Passwords и TeamCity по мере поступления трафика.
Внутренние метрики TeamCity о сборках и очереди требуют отдельной
учётной записи с разрешением View usage statistics.
Исходные журналы CI не собираются, поскольку они могут содержать секреты.

Edit `build_dashboards.py`, regenerate JSON, and commit both. When introducing folder mounts, confirm the three dashboard ConfigMaps in the observability application before checking Grafana rollout:

```sh
python3 infrastructure/observability/build_dashboards.py
python3 infrastructure/observability/check_dashboards.py http://PROMETHEUS:9090
```

The checker executes every PromQL expression against a real Prometheus and
fails on invalid queries or missing infrastructure data. It separately reports
idle HTTP metrics. An idle
latency histogram has no quantile; it must not be presented as zero latency.
Transaction panels count HTTP submission outcomes, not downstream settlement.

The default kube-prometheus-stack rules cover node CPU, filesystem capacity,
CrashLoop and deployment availability. `resources/alerts.yaml` adds API,
PostgreSQL, workload scrape and memory-pressure rules. API latency and
error alerts require meaningful request volume. Notification delivery is not
configured; Alertmanager can receive a real notification route in a later stage.

### Проверки сайтов и TLS

Prometheus проверяет десять публичных HTTPS-маршрутов каждую минуту с Linux VM. Список целей находится в манифестах Probe. Проверка проверяет доверие к цепочке сертификатов и ожидаемый статус первого ответа. Для закрытой страницы TeamCity ожидается 401. Два сервиса проверяются по своим ответам о состоянии: FinOps API и Grafana. Для замера доступности из независимой сети нужен отдельный внешний наблюдатель.

Дашборд «Веб-трафик и HTTPS» показывает результаты по адресу, HTTP-статусы, задержку и остаток срока цепочки сертификатов. Алерты видны в Grafana и Alertmanager после пяти минут сбоя проверки и за 14 дней до истечения сертификата. Правила добавлены с уровнем warning.

В дашборде Kubernetes сравнивайте готовые и запрошенные реплики Deployment и StatefulSet. Таблица ошибок показывает причины сбоя запуска и OOM с недавним перезапуском. В журнале FinOps видны только разрешённые диагностические события API и бота. Для PostgreSQL дополнительно отслеживаются очередь пула API и процент занятых подключений. Число профилей, новых регистраций и действующих сессий доступно в приложении FinOps на дашборде Grafana в агрегированном виде.

## Operations

Use `kubectl --kubeconfig=/home/sniper541/.kube/config` on the server.
Check Argo application health, pod readiness, PVC binding, TLS validity and
Prometheus targets after changes. Allow up to ten minutes for initial Grafana
migrations; normal restarts should be much faster.

The Grafana PVC is 2 GiB on local-path. This is persistence, not an off-node
backup or high availability. Back up the PVC together with its Grafana encryption
key before upgrades or host recovery.

Review VM memory before Stage 18.3. An 8-GiB node has limited headroom for the
existing platform plus Prometheus and Grafana; 16 GiB is recommended before
adding Loki/Alloy. Neither Loki nor Alloy is installed by this stage.

## Application logs

Дашборд «Диагностика API и Telegram» содержит ошибки API и события бота.
Grafana Explore also exposes the `FinOps Loki` datasource. Select the app and parse
the allowlisted JSON. For example, API errors can be found with this query.

```logql
{app="finops-api"} | json | status >= 500
```

Search both services by a server-issued `X-Request-ID` with the following
query, substituting the request ID under investigation.

```logql
{app=~"finops-api|finops-bot"} | json | request_id="<request-id>"
```

Alloy reads pod logs only from the FinOps namespace and keeps only validated
API and bot events. The collector drops lines containing unexpected fields
and suppresses unstructured output. Logged API paths are route templates;
paths, bodies, headers, account identifiers and financial values from clients
are excluded. The request ID stays in the JSON record, outside stream labels.
Loki is internal and its ingress is scoped to Alloy and Grafana.

Retention is 24 hours with asynchronous compactor deletion. An ephemeral
768 MiB Loki volume caps the working data allocation. Logs expire earlier
if the pod is replaced. Alloy accepts up to ten entries per second with a
burst of 30 and drops excess lines. Prometheus continues to count requests
even when the log rate limit drops an event.

[Telegram alerts](TELEGRAM_ALERTS.md)

# FinOps Platform observability

Grafana is a standalone ArgoCD application at https://grafana.sniper541.com.
The maintained `grafana-community/grafana` chart is pinned to 13.2.7,
Grafana to 13.2.3. Prometheus remains in kube-prometheus-stack 91.9.0.
Persistent resources are reconciled from this directory and the ArgoCD
application manifests in `../argocd`.

## Authentication and secret rotation

Grafana uses the `grafana` confidential Keycloak client in realm `finops`.
The callback is `/login/generic_oauth`; code flow requires PKCE S256.
Refresh tokens and automatic SSO login are enabled. During migration, use /login?disableAutoLogin=true for the local login form.
Basic Auth, anonymous access and initial local administrator creation are disabled.
Verify local administrator access and dashboard permissions before removing OAuth.
The `grafana_roles` claim maps the explicitly assigned realm role
`grafana-admin` to GrafanaAdmin. Other authenticated users receive Viewer.
`mikhail` has the administrator role. Role synchronization remains enabled.

Grafana mounts the Kubernetes Secret `monitoring/finops-grafana-credentials`
through its Helm chart. It reads `oauth-client-secret` and `secret-key` via file
providers from the read-only directory `/etc/finops/credentials`. Values are
installed separately from GitOps manifests and protected by K3s Secret encryption.
Rotate the OAuth client secret in Keycloak and Kubernetes together, then restart
Grafana. Keep the encryption key stable alongside Grafana's PVC. Changing it
makes stored encrypted data unreadable. The former Vault path `finops/data/grafana`
is retained during migration for rollback.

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

Five dashboards are provisioned in **FinOps Platform**. Platform Overview is home.
Edit `build_dashboards.py`, regenerate JSON, and commit both:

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

# FinOps Telegram alerts

The production Alertmanager accepts opt-in AlertmanagerConfig resources in the
`finops` namespace. The dedicated Cloudflare Worker runs
[`telegram-alerts-worker.mjs`](telegram-alerts-worker.mjs). Deploy this module
before enabling the receiver. Keep Worker invocation logging and tracing off.

Set `TELEGRAM_BOT_TOKEN` and `ALERTS_RELAY_SECRET` as Cloudflare Worker
Secrets. Use a random relay secret of at least 32 bytes. Store the same relay
secret in Kubernetes Secret `finops-alertmanager-relay`, key `bearer-token`.
Keep credentials, chat IDs and Telegram updates out of Git and terminal output.

To configure a new bot, the owner opens its private chat and sends `/start`.
Before setting `TELEGRAM_CHAT_ID`, use an authenticated POST to `/setup-chat`
from Linux. Save the response directly to a protected file. The endpoint
returns a chat ID only when there is exactly one distinct private chat with
`/start` in the pending updates. Confirm the destination with the owner before
saving the ID as Worker Secret `TELEGRAM_CHAT_ID`. That disables `/setup-chat`.

Apply the following live configuration after provisioning all secrets. The
custom webhook payload requires Alertmanager 0.32 or newer. It sends only the
status and alert name to Cloudflare.

```yaml
apiVersion: monitoring.coreos.com/v1alpha1
kind: AlertmanagerConfig
metadata:
  name: finops-telegram
  namespace: finops
  labels:
    finops-telegram: enabled
spec:
  route:
    receiver: finops-telegram
    groupBy: [alertname]
    groupWait: 5s
    groupInterval: 30s
    repeatInterval: 4h
    matchers:
      - name: finops_notify
        matchType: "="
        value: "true"
      - name: alertname
        matchType: "="
        value: FinOpsDeliveryProbe
  receivers:
    - name: finops-telegram
      webhookConfigs:
        - url: https://finops-alerts-telegram.sniper28-06-541.workers.dev/alerts
          sendResolved: true
          timeout: 12s
          httpConfig:
            followRedirects: false
            authorization:
              credentials:
                name: finops-alertmanager-relay
                key: bearer-token
          payload: '{"status":"{{ .Status }}","alertname":{{ .CommonLabels.alertname | toJson }}}'
```

Check that the operator loaded the receiver and its route without printing
Alertmanager configuration. Send one synthetic alert named `FinOpsDeliveryProbe`
via the internal Alertmanager v2 alerts API through a loopback port-forward.
Use labels `namespace=finops` and `finops_notify=true`. Leave annotations and
generator URL empty. Set an expiry two minutes ahead, wait for the firing
message and let the alert expire. Verify one firing and one resolved
notification, then deploy the [operational route](resources/telegram-alerts.yaml)
through the observability Argo CD application. Its allowlist must match the
operational alert names in the Worker and the `finops_notify: "true"` rules.

Disable the test route by removing its opt-in label before GitOps adoption.
After adoption, remove the opt-in label in Git and sync observability to
disable the operational route. Keep the relay Secret in place for recovery
until the owner authorizes its removal. Notifications render only the alert
state and the allowlisted alert name.

## Planned VM shutdown

Prometheus and Alertmanager run on the VM. While it is powered off they
cannot evaluate alerts or send Telegram notifications. The bot, API and
PostgreSQL checks require ten continuous minutes of failure, giving services
time to become ready after boot. Backup failure and freshness thresholds
still apply when monitoring is running.

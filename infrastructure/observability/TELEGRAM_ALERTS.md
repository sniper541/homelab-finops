# FinOps Telegram alerts

The production Alertmanager accepts opt-in AlertmanagerConfig resources in the
`finops` namespace. There is no receiver enabled until the owner sets up a
dedicated Telegram bot and opens its service chat. Store the token in a Secret
named `finops-alertmanager-telegram`, key `bot-token`, and keep the numeric chat
ID in the live AlertmanagerConfig. Supply both through a protected channel on the
Linux server. Keep the token, chat ID and rendered configuration out of Git,
terminal output and shared incident reports.

Start with this AlertmanagerConfig template. Apply it only after the owner has
prepared the destination. Replace the illustrative numeric ID locally.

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
      telegramConfigs:
        - botToken:
            name: finops-alertmanager-telegram
            key: bot-token
          chatID: 0
          parseMode: HTML
          sendResolved: true
          message: 'FinOps {{ .Status }}: {{ .CommonLabels.alertname }}'
```

Check that the operator loaded the receiver and its route without printing
Alertmanager configuration. Send one synthetic alert named `FinOpsDeliveryProbe`
via the internal Alertmanager v2 alerts API through a loopback port-forward.
Use labels `namespace=finops` and `finops_notify=true`. Leave annotations and
generator URL empty. Set an expiry two minutes ahead, wait for the firing
message and let the alert expire. Verify one firing and one resolved
notification, then update the route matcher to the following allowlist using
`matchType: "=~"`.

```text
FinOpsBotUnavailable|FinOpsAPIUnavailable|FinOpsBackupFailed|FinOpsBackupCheckStale|FinOpsPostgreSQLDown
```

The test route can be disabled by removing the opt-in label from the live
AlertmanagerConfig. Keep the token Secret in place for recovery until the
owner authorizes its removal. Notifications render only the alert state and
the allowlisted alert name.

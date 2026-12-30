# Эксплуатация FinOps

## Дежурная проверка

1. Сверьте UTC, версию GitOps и активные образы. Проверьте узел, свободное место и inode, память, I/O, PSI и ошибки systemd. Работайте через утверждённый kubeconfig.
2. Проверьте Pod, rollout, EndpointSlice, Certificate и Argo CD. Сопоставьте запущенные образы, GitOps-ревизию и статусы Synced и Healthy. PostgreSQL и инфраструктурные компоненты проверьте отдельно.
3. Для 503 сравните `/health/live` и `/health/ready` обеих реплик API. Сверьте подключение PostgreSQL, метрики пула, лимиты CPU и состояние файла с ротируемыми credentials. Читайте только безопасные поля журналов и метаданные.
4. Проверьте публичные health-пробы и отказ защищённых маршрутов анониму. Для проблемного запроса используйте серверный ID в Loki. [Порядок диагностики](../infrastructure/observability/VALIDATION.md).
5. У бота должно быть ровно одно готовое polling-приложение. При потере готовности проверьте Worker по [руководству бота](../applications/bot/README.md). [Доставка Alertmanager](../infrastructure/observability/TELEGRAM_ALERTS.md) проверяется отдельно.

```bash
export KUBECONFIG="$HOME/.kube/config"
kubectl -n argocd get applications
kubectl -n finops get deployment,statefulset,pod
kubectl -n finops get endpointslice
curl -fsS https://api.sniper541.com/health/ready
curl -fsS https://app.sniper541.com/health
```

## Выпуск и возврат

Дождитесь завершения CI и сверьте ссылку на образ в автоматическом GitOps-коммите. Для API это digest, для Web и Bot — тег коммита. Проверьте обновление и готовность всех реплик. Для существенного изменения PostgreSQL проверьте внешнюю копию, испытайте миграцию и её возврат на восстановленной БД, затем оцените совместимость образов. При регрессии подготовьте revert проверенного коммита. Откат схемы требует своей проверки. [Восстановление](BACKUP_RESTORE.md).

При временном FailedScheduling сравните requests новых Pod с распределением ресурсов на узле. У API `maxSurge: 1` и `maxUnavailable: 0`. Дождитесь освобождения ресурсов при наличии прогресса. При остановке прогресса сверяйте события и пробы до новых поставок. Проверяйте версии API, Web и Bot по отдельности.

Откат API до реализации корзины меняет семантику удаления. Сохраняйте фильтр `deleted_at` и маршруты `POST /transactions/{id}/trash` и `POST /transactions/{id}/restore`.

## Резервные копии и управление доступом

Расписание и критерии проверенного поколения описаны в [BACKUP_RESTORE.md](BACKUP_RESTORE.md). Периодически повторяйте изолированное восстановление. Сверяйте результат Windows Task Scheduler и алерты свежести. Для аварии полной VM нужен согласованный отдельный план переключения.

Роль Owner и обязательная MFA проверяются в чистой сессии из кабинета владельца. Тестовые финансовые операции выполняйте только в изоляции. Ротация служебных credentials использует узкие права PostgreSQL и Kubernetes Secrets. [Контроль доступа](SECURITY.md).

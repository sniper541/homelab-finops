# Этап 19 · 26.12.2026
Проверен baseline 748c235. 9 Synced, 3 Progressing. API, bot и Kafka UI лишены инъекции Vault. Повторный server-side dry run всех трёх Pod подтвердил injected, init и mounts. 104 PromQL, шесть idle, 0 ошибок. Каталог processed_kafka_events совпадает с 0f1f327441cb. Следом восстановить готовность через GitOps, проверить endpoints и изолированные миграции. Согласовать получателя копий, канал уведомлений, Owner и открытие регистрации отдельно. Все пять критериев релиза FAIL.

19.1. Добавлены startupProbe API, startup/readiness Kafka UI и FinOpsAPIUnavailable. Server dry run успешен, запрос обнаружил отказ. 43 теста backend прошли на одноразовом PostgreSQL 17 с временной зависимостью prometheus-client. CI и фактическую готовность проверить после push.

19.3. Backend CI и Security для 65b7f61 прошли. Испытан dry run шести шаблонов. Новая admission policy ограничена их ServiceAccount и CREATE Pod. При отказе проверять события FailedCreate, не отключать общий webhook. Проверить typeChecking и dry run после синхронизации.

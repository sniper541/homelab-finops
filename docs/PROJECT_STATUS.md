# Этап 19 · 26.12.2026
Проверен baseline 748c235. 9 Synced, 3 Progressing. API, bot и Kafka UI лишены инъекции Vault. Повторный server-side dry run всех трёх Pod подтвердил injected, init и mounts. 104 PromQL, шесть idle, 0 ошибок. Каталог processed_kafka_events совпадает с 0f1f327441cb. Следом восстановить готовность через GitOps, проверить endpoints и изолированные миграции. Согласовать получателя копий, канал уведомлений, Owner и открытие регистрации отдельно. Все пять критериев релиза FAIL.

19.1. Добавлены startupProbe API, startup/readiness Kafka UI и FinOpsAPIUnavailable. Server dry run успешен, запрос обнаружил отказ. 43 теста backend прошли на одноразовом PostgreSQL 17 с временной зависимостью prometheus-client. CI и фактическую готовность проверить после push.

19.3. Backend CI и Security для 65b7f61 прошли. Испытан dry run шести шаблонов. Новая admission policy ограничена их ServiceAccount и CREATE Pod. При отказе проверять события FailedCreate, не отключать общий webhook. Проверить typeChecking и dry run после синхронизации.

## 19 → 20 · 26.12.2026
Проверено d138b8d. Security прошёл, Backend CI и Bot CI успешны на 65b7f61 и b40f5e8. После GitOps 9/9 Synced Healthy, 40/40 Ready, API live и ready 200, без токена auth/me и transactions 401, Kafka UI 200 после двух редиректов. Шесть dry run инъекции успешны, у политики нет type warnings. FinOpsAPIUnavailable inactive / ok. PromQL 104, ошибок 0. Iowait при rollout до 68%. Реальные Telegram сообщения, вход и датаcорс требуют отдельной проверки.

20.1. Пройдено 47 pytest на одноразовой PostgreSQL 17, включая три состояния legacy-таблицы и точность остатка. Рабочая БД без изменений. Следом проверить копию схемы, зашифрованный backup с restore и модель счетов. Не применять новые ревизии без проверенной копии.

Consumer. Четыре изолированных теста с mock прошли. При ошибке процесс прекращает чтение до следующего сообщения. Удалён вывод финансовых полей обработчиком. Проверить CI и lag после GitOps.

### 20.2 · изолированная ветка stage20/ledger
Миграция a62001ed9b42 подготовлена, в рабочей БД не применена. 49 тестов PostgreSQL 17 проходят. Проверен upgrade структуры public из PostgreSQL 16 с копией только alembic_version, без данных пользователей. После обновления в обеих БД по 11 таблиц. Это не restore данных. В main последняя проверенная поставка b2cfc81, 9 Synced Healthy, Backend CI, Kafka Consumer CI и Security прошли. Перед объединением проверить изменения main и готовую резервную копию.

Далее нужны безопасные права runtime, запрет циклов категорий, API кошельков, связывание идентичностей и верификация rollback. До явного сопоставления историческим операциям не назначать кошелёк и валюту. Не включать массовую регистрацию.

# Изменения
## 26.12.2026 · этап 19
Сохранены план 19–32, критерии приёмки и исходные ограничения. Проведён повторный dry run инъекции Vault для API, bot и Kafka UI.

19.1. Добавлены startupProbe API, startup/readiness Kafka UI и FinOpsAPIUnavailable. Server dry run успешен, запрос обнаружил отказ. 43 теста backend прошли на одноразовом PostgreSQL 17 с временной зависимостью prometheus-client. CI и фактическую готовность проверить после push.
19.2. Telegram обрабатывает команды и callback только в личном чате отправителя. Ввод суммы через Decimal. Девять тестов прошли локально.

# Текущее состояние Homelab FinOps

Последнее обновление: 28.12.2026. План и критерии — в [ROADMAP](ROADMAP.md); прежняя хронология целиком сохранена в [архиве](archive/PROJECT_STATUS_history_through_2026-12-28.md).

## Текущая точка

- **Первый незавершённый этап:** 26, административная панель и безопасное назначение Owner. Следующий этап не начинать до выполнения критериев ROADMAP.
- API image `3205faa4c2c0367775e1660ed52778686277fb42` и Web rollout 2/2 Running проверены. Owner сводка, аудит и `/admin/status` успешно открылись после свежего MFA; Prometheus доступен, API/Telegram Bot/PostgreSQL healthy, API 5xx за 5 минут = 0.
- Audit log требует Owner, свежую MFA и подтверждённую пару; ответ ограничен event ID, actor ID, действием, временем и результатом. Миграция `a62401ed9b42` разрешает чтение только этих колонок.
- DAU/WAU/MAU считаются для активных web-профилей по времени последней принятой аутентификации клиента `finops-web` в rolling окнах 24 часа, 7 и 30 дней. Timestamp обновляется не чаще раза в 5 минут, без истории активности и без финансовых данных. Миграция `a62501ed9b42` добавляет поле и точечные права.
- CI: 116 backend-тестов прошли; Web CI: тесты, production build, Trivy и SBOM прошли. API 2/2 Ready на `0d0e234`; Web 2/2 Ready на `aa85cce`. Одноразовый Alembic Job применил `a62401ed9b42` и `a62501ed9b42` (exit 0). Runtime metadata подтверждает колонку активности и точечные grants; table-wide audit SELECT и request_id SELECT запрещены. В проверенном окне после миграции UndefinedColumn не было.

## Осталось и продолжение

1. Уже подтверждены свежая MFA, Vault pin, отказ не-Owner и успешное назначение `finops-owner`; Owner смог открыть сводку и audit log.
2. Read-only статус интеграций работает. Aggregate Telegram Bot API counter за 5 минут добавлен без Telegram ID и миграции; Backend/Web CI, Security и Telegram integration прошли. GitOps manifest обновлён на API/Web image `0ae2a26448e2a4276016120fd4441e6a0b6cd6ff`. Следующее: проверить rollout и отображение счётчика после authenticated bot request.
3. Далее остаются: безопасное управление доступом, блокировка/разблокировка, ограничение регистрации, системные уведомления и статус резервных копий; инфраструктурные ссылки уже доступны Owner.
4. После каждого проверенного подэтапа обновлять статус. Не переходить к этапам 27–32 до закрытия этапа 26. Почта и восстановление по email отложены до финала по решению владельца.

## Блокеры и ограничения

- Backend test venv на сервере не содержит `psycopg_pool`, а Node.js отсутствует; локальные целевые backend/web тесты не стартуют. CI прошёл: Backend, Web, Security и Telegram integration. Не изменять рабочие окружения.
- Миграции не запускаются автоматически. Dedicated finops_migrator пока отсутствует; выполненный разовый Job использовал обязательную Vault injection и только согласованный bootstrap/admin secret. Для следующих миграций нужен задокументированный безопасный запуск или отдельная ограниченная Vault migration role.
- Сохранять минимальные права, приватность audit log и архитектуру Git → GitHub → Argo CD → Kubernetes.

Решения и актуальные проблемы: [DECISIONS](DECISIONS.md), [KNOWN_ISSUES](KNOWN_ISSUES.md).

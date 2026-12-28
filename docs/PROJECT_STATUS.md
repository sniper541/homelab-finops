# Текущее состояние Homelab FinOps

Последнее обновление: 28.12.2026. План и критерии — в [ROADMAP](ROADMAP.md); прежняя хронология целиком сохранена в [архиве](archive/PROJECT_STATUS_history_through_2026-12-28.md).

## Текущая точка

- **Первый незавершённый этап:** 26, административная панель и безопасное назначение Owner. Следующий этап не начинать до выполнения критериев ROADMAP.
- API rollout `22ea173` (GitOps `a3cb223`) завершён, 2/2 pod Ready. Owner роль `finops-owner` назначена после сверки разрешённой Telegram-пары с Vault; после повторного входа Owner UI открыл сводку и журнал аудита. Web/API изменение статуса интеграций прошло CI; GitOps manifest указывает API image `3205faa4c2c0367775e1660ed52778686277fb42`. Web rollout завершён (2/2 Running). Owner UI показывает кнопку, но запрос `/admin/status` вернул отказ; API pods в последнем выводе сохранили прежний ReplicaSet. Нужно проверить фактический API image и завершение его rollout.
- Audit log требует Owner, свежую MFA и подтверждённую пару; ответ ограничен event ID, actor ID, действием, временем и результатом. Миграция `a62401ed9b42` разрешает чтение только этих колонок.
- DAU/WAU/MAU считаются для активных web-профилей по времени последней принятой аутентификации клиента `finops-web` в rolling окнах 24 часа, 7 и 30 дней. Timestamp обновляется не чаще раза в 5 минут, без истории активности и без финансовых данных. Миграция `a62501ed9b42` добавляет поле и точечные права.
- CI: 116 backend-тестов прошли; Web CI: тесты, production build, Trivy и SBOM прошли. API 2/2 Ready на `0d0e234`; Web 2/2 Ready на `aa85cce`. Одноразовый Alembic Job применил `a62401ed9b42` и `a62501ed9b42` (exit 0). Runtime metadata подтверждает колонку активности и точечные grants; table-wide audit SELECT и request_id SELECT запрещены. В проверенном окне после миграции UndefinedColumn не было.

## Осталось и продолжение

1. Уже подтверждены свежая MFA, Vault pin, отказ не-Owner и успешное назначение `finops-owner`; Owner смог открыть сводку и audit log.
2. Read-only Owner endpoint `/admin/status` и UI карточка API, Telegram Bot, PostgreSQL и 5xx за 5 минут через Prometheus прошли Backend/Web CI и Security. GitOps image обновлён; Web 2/2 Running. Следующее: выяснить, почему API pods ещё на старом ReplicaSet и запрос статуса отклоняется; проверить image deployment и применённый pod template.
3. После этого остаются критерии Stage 26: активность Telegram, управление доступом, блокировка/разблокировка, ограничение регистрации, системные уведомления и статус резервных копий; инфраструктурные ссылки уже доступны Owner.
4. После каждого проверенного подэтапа обновлять статус. Не переходить к этапам 27–32 до закрытия этапа 26. Почта и восстановление по email отложены до финала по решению владельца.

## Блокеры и ограничения

- Backend test venv на сервере не содержит `psycopg_pool`, а Node.js отсутствует; локальные целевые backend/web тесты не стартуют. CI прошёл: Backend, Web, Security и Telegram integration. Не изменять рабочие окружения.
- Миграции не запускаются автоматически. Dedicated finops_migrator пока отсутствует; выполненный разовый Job использовал обязательную Vault injection и только согласованный bootstrap/admin secret. Для следующих миграций нужен задокументированный безопасный запуск или отдельная ограниченная Vault migration role.
- Сохранять минимальные права, приватность audit log и архитектуру Git → GitHub → Argo CD → Kubernetes.

Решения и актуальные проблемы: [DECISIONS](DECISIONS.md), [KNOWN_ISSUES](KNOWN_ISSUES.md).

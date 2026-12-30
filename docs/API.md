# API FinOps

Рабочий базовый URL — [api.sniper541.com](https://api.sniper541.com/). Публичные пробы `GET /health/live` и `GET /health/ready` доступны без рабочего профиля. `GET /version` возвращает служебный маркер. Фактический выпуск сверяйте по образу и GitOps-ревизии. [Порядок проверки](RUNBOOK.md#выпуск-и-возврат). Перед автоматизацией сверяйте схему OpenAPI экземпляра API и модели Pydantic в исходниках.

| Назначение | Маршруты |
| --- | --- |
| Web-вход | `/auth/native/policy`, `/auth/native/login/start`, `/auth/native/login/totp`, `/auth/native/login`, `/auth/native/session`, `/auth/native/telegram` |
| Mini App | `POST /auth/miniapp/launch`, `POST /auth/miniapp/resume`, `POST /auth/miniapp/logout` |
| Кошельки и остатки | `GET /wallets`, `GET /wallets/totals` |
| Проводки | `POST /entries`, `PUT /entries/{entry_id}`, `GET /transactions`, `POST /transactions/search` |
| Категории | `GET /categories`, `POST /categories`, `PATCH /categories/{category_id}` |
| Планирование и отчёт | `GET /plans`, `POST /plans/rules`, `GET /reports/summary` |
| CSV | `POST /imports/csv/preview`, `POST /imports/csv/confirm` |
| Профиль и администрирование | `/me/preferences`, `/admin/session-check`, `/admin/summary` |
| Бот | `/bot/*`, отдельная авторизация Kubernetes |

Web и Mini App получают HttpOnly Cookie. Изменяющие запросы с Cookie проходят проверку Origin. Для идемпотентной записи используйте один и тот же `Idempotency-Key` при повторе той же операции. Обновление записи передаёт последнюю версию. При HTTP 409 обновите состояние перед повторной правкой.

Для входа из браузера отправьте email и пароль в `POST /auth/native/login/start`. Для обычного профиля с подтверждённым email успешная проверка пароля сразу возвращает 204. Если для входа владельца нужен TOTP, ответ 202 выдаёт промежуточную HttpOnly Cookie на три минуты. Отправьте поле `code` в `POST /auth/native/login/totp` с этой Cookie. Ответ 204 устанавливает сессию на семь суток. Поле `remember: true` сохраняет подтверждение в защищённой Cookie на семь суток. С ней первый шаг может завершиться ответом 204 после проверки пароля и выдать сессию до конца исходного срока. `POST /auth/native/logout` отзывает сессию. Параметр запроса `forget_browser=true` дополнительно очищает подтверждение в браузере. При HTTP 409 начните вход заново. Для существующих клиентов `POST /auth/native/login` принимает email, пароль и TOTP в одном запросе. У «Сводки» отдельная проверка свежего входа владельца.

При HTTP 401 требуется новый вход, при 403 проверьте право и контекст. При временной перегрузке возможны 429 и 503. Учитывайте `Retry-After` при его наличии. Для поддержки сохраняйте код и серверный `X-Request-ID`. Удаляйте из отчётов Cookie, токены, коды и тела финансовых запросов.

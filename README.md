# Homelab FinOps

Учёт личных финансов с одним профилем в Web, боте Telegram и Telegram Mini App. Проект развёрнут на собственном K3s и включает доставку через GitOps, диагностику и проверяемые резервные копии.

- Кошельки в разных валютах, доходы и расходы, переводы между своими счетами.
- Категории с иконками, история, отчёты, бюджеты, цели и подписки.
- Привязка Telegram к существующему профилю, изоляция профилей в API и PostgreSQL.
- Экспорт и импорт данных, управление сессиями и настройки профиля.

![Экран входа FinOps](docs/screenshots/login.png)

![Обзор FinOps с синтетическими данными](docs/screenshots/dashboard.png)

## Технологии и эксплуатация

| Область | Компоненты |
| --- | --- |
| Приложения | React, TypeScript, Vite, Nginx, FastAPI, python-telegram-bot |
| Данные | PostgreSQL 16, Alembic, разграничение строк, пул подключений |
| Платформа | Одноузловой K3s, Traefik, cert-manager, Argo CD |
| Поставка | GitHub Actions, GHCR, Trivy, SBOM |
| Наблюдаемость | Prometheus, Grafana, Alertmanager, Alloy, Loki |
| Восстановление | Внешняя проверяемая ежедневная копия, отдельное хранение credentials под Windows DPAPI |

Две реплики Web и API позволяют выполнять штатные обновления. Узел K3s и локальное хранилище остаются единой точкой отказа. Замеры нагрузки относятся к одному API с ограниченными ресурсами и синтетическому профилю запросов.

## Документация

- [Архитектура](docs/ARCHITECTURE.md) · [API](docs/API.md) · [Руководство пользователя](docs/USER_GUIDE.md) · [Telegram Bot](applications/bot/README.md)
- [Эксплуатация](docs/RUNBOOK.md) · [Восстановление](docs/BACKUP_RESTORE.md) · [Безопасность](docs/SECURITY.md)
- [Приёмка и нагрузка](docs/TESTING.md#этап-30--регрессия-и-нагрузка) · [Готовность релиза](docs/RELEASE_READINESS.md) · [План](docs/ROADMAP.md)

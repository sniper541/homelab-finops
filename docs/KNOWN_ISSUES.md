# Исходные проблемы
- P0. API 0/2, live 200, ready 503, у четырёх Pod нет инъекции Vault при failurePolicy Ignore.
- P1. Bot proxy и Kafka UI в BackOff. Алерт API проверял только метрики. Alertmanager null. Нет доверенного TLS у Argo CD и отдельного Nginx.
- P1. 4d68481b1a7f удаляет transactions, baseline не создаёт её. Нельзя запускать вслепую. Нет доказательства восстановления из копии. Consumer может продвинуть offset после ошибки и пишет финансовые поля в журнал.
- P2. Iowait 53% при MemAvailable около 2,7 GiB в пике запуска. Нужна корреляция с хостом. Таймер аудита однажды сработал до старта Vault.
- Актуальные статусы в PROJECT_STATUS.md.

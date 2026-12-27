# Telegram · Worker

Один Deployment с одной репликой и Recreate. Образ из Bot CI после тестов, Trivy и SBOM. Конфигурация в deployment.yaml. Изменения через GitOps. Не запускать второй экземпляр или ручной getUpdates с рабочим ключом. Включён только polling. Активный webhook блокирует запуск до отдельного решения.

- TELEGRAM_API_URL строго https://telegram-api-proxy.sniper28-06-541.workers.dev
- В Vault KV v2 finops → bot хранятся TELEGRAM_PROXY_SECRET (те же 64 hex-символа, что PROXY_SECRET Worker, без Bearer) и KEYCLOAK_CLIENT_SECRET (клиент finops-bot). Оба обязательны. Настоящий BOT_TOKEN используется только Worker. В SDK передаётся несекретный маркер.
- Сохранить оба поля в одной новой версии KV, при ротации Worker синхронно обновить его секрет. Init-инъекция не обновляет уже запущенный процесс. Перезапустить через изменение аннотации шаблона Pod в Git. Разовый перезапуск и диагностика ниже. Не печатать окружение, тело запросов, ответы, файлы Vault и сырые логи.
- Worker обрабатывает данные чатов. Не включать журналирование тел. BaseRequest проверяет origin и метод до добавления Bearer, редиректы запрещены. Поддержаны GET, JSON, form и multipart. Скачивание файлов не поддерживается. Не использовать get_file для последующей загрузки.
- getUpdates 45 секунд, read 65. Около 1920 запросов за пустые сутки без учёта запусков, сообщений и сбоев. Проба локальная. При 401, 403 и 409 polling ждёт не менее 5 минут, при 429 учитывает retry_after. Для сетевых сбоев и 5xx применяется ограниченный exponential backoff с jitter. POST отправки сообщений при неизвестном результате повторно не вызывается.
- Состояние диалога в памяти. После перезапуска при необходимости открыть /history и заново начать незавершённый ввод. Telegram offset передаётся после обработки. Повтор финального update защищён серверной квитанцией, отдельные новые команды имеют разные ключи.

```bash
cd /home/sniper541/homelab-finops
k(){ kubectl --kubeconfig=/home/sniper541/.kube/config "$@"; }
k -n finops get pods -l app=finops-bot
k -n finops logs deploy/finops-bot -c finops-bot --tail=100 | grep -Ex 'Worker identity verified, polling started|Polling successful|Polling paused [A-Za-z]+ [0-9]+|Handler failure [A-Za-z]+|Callback dispatched|Update dispatched|Callback acknowledgement skipped [A-Za-z]+|Worker status [0-9]+|Worker timeout [A-Za-z]+ [A-Za-z]+|Startup failed [A-Za-z]+'
# Только для согласованного перезапуска
k -n finops rollout restart deployment/finops-bot
k -n finops rollout status deployment/finops-bot --timeout=240s
```

При аварии остановить polling через replicas 0 в Git. Для возврата использовать проверенную версию Worker-клиента и совместимый манифест с действующим ключом. При откате только манифеста убедиться, что CI не заменит выбранный тег. Старый образ с туннелем требует прежних секретов, доступного VPS и совместимого API. Автоматически не возвращать его. Схему БД не откатывать.

В изоляции из applications/bot с установленным requirements.txt запустить python -m unittest discover -s tests -v. Проверить /start, /menu, «Счета» и «Настройки» в личном чате. Не создавать тестовые записи в рабочей БД.

## Подключить кабинет
Для нового пользователя сначала /start, затем /link в личном чате. Войти на https://app.sniper541.com/ и вставить код. Команду /linkconfirm с ответным кодом отправить тому же боту. Обновить кабинет и сравнить /settings с «Показать привязку». Для отмены /linkcancel. При наличии только Web-профиля начать в кабинете и открыть бота через ссылку с параметром start=connect, которая не регистрирует профиль. Отправить /linkaccept с кодом и подтвердить ответ в том же браузере. Никому не передавать коды. Уже связанные профили не менять.

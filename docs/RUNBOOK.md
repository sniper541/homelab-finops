# Дежурная проверка
1. Сверить время UTC, git status, HEAD, revision и health Argo. Проверить free, df, vmstat, iostat, PSI и ошибки systemd.
2. Проверить узел, события, rollout, EndpointSlice ready, Certificate. Для 503 сравнить live, ready и доступность БД.
3. Проверить injected, init и монтирование. Сделать dry run Pod на основе шаблона Deployment. При провале проверить Injector, seal и роль. Повторный запуск процесса не повторяет admission.
4. После GitOps проверить образ, готовность, публичные коды и отказы без авторизации. При регрессии подготовить revert конкретного коммита, проверить совместимость БД. Не применять reset или удаление томов.

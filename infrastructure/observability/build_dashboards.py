"""Generate provisioned dashboards using Grafana's native panels."""
import json
from pathlib import Path

ROOT = Path(__file__).parent
DS = {'type': 'prometheus', 'uid': 'prometheus'}
CPU = '100 * (1 - avg(rate(node_cpu_seconds_total{mode="idle"}[$__rate_interval])))'
RAM = '100 * (1 - sum(node_memory_MemAvailable_bytes) / sum(node_memory_MemTotal_bytes))'
DISK = '100 * (1 - min(node_filesystem_avail_bytes{mountpoint="/",fstype!="rootfs"} / node_filesystem_size_bytes{mountpoint="/",fstype!="rootfs"}))'
API = 'finops_http_requests_total'
UP = 'up{job="monitoring/finops-api"}'
RATE = f'sum(rate({API}[$__rate_interval]))'
# A quiet API has zero traffic only when its collector is still reachable.
ZERO = f'(0 * min({UP}))'
HTTP_RATE = f'({RATE}) or {ZERO}'
P95 = 'histogram_quantile(0.95, sum by (le) (rate(finops_http_request_duration_seconds_bucket[$__rate_interval])))'
PODCPU = 'sum by (pod) (rate(container_cpu_usage_seconds_total{container!="",container!="POD",namespace=~"$namespace",pod=~"$pod"}[$__rate_interval]))'
PODRAM = 'sum by (pod) (container_memory_working_set_bytes{container!="",container!="POD",namespace=~"$namespace",pod=~"$pod"})'


HINTS = {
    'Открытые веб-соединения': 'Текущее число клиентских соединений на входах HTTP и HTTPS.',
    'Объём входящего и исходящего трафика': 'Сколько байт в секунду шлюз получает и отправляет через HTTPS.',
    'Соединения по точке входа': 'Число соединений на каждой точке входа шлюза.',
    'Доступные экземпляры API': 'Число реплик API, с которых Prometheus успешно получает метрики.',
    'Запросы в обработке': 'Число запросов, которые обрабатываются прямо сейчас во всех репликах API.',
    'Перезапуски за час': 'Сколько раз контейнеры перезапустились за последний час. Рост помогает заметить аварии и нехватку ресурсов.',
    'Доля ошибок сервера · 5xx': 'Процент запросов API, которые завершились серверной ошибкой.',
    'RAM процесса API': 'Объём физической памяти в байтах, занимаемой каждым процессом API.',
    'Доступность каждого экземпляра API': '1 — Prometheus получает метрики реплики. 0 — сбор завершился ошибкой.',
    'Возраст курсов валют': 'Секунды с даты действия последнего набора курсов. Рост показывает, когда курсы устаревают.',
    'Обновление курсов валют': 'Число попыток обновления в секунду по результату. Ошибки помогают обнаружить проблемы источника.',
    'Возраст проверки резервной копии': 'Секунды с последней зарегистрированной проверки. Рост больше суток помогает обнаружить пропуск задания.',
    'Зарегистрированные профили': 'Общее число профилей FinOps без идентификаторов пользователей.',
    'Регистрации · 24 часа': 'Число профилей, созданных за последние 24 часа.',
    'Telegram · входящие обновления': 'Входящие события Telegram в секунду и число событий, обработку которых ограничила защита от частых запросов.',
    'Telegram · ошибки воркера': 'Частота ошибок Telegram-воркера в секунду по этапу обработки.',
    'Напоминания · исходы доставки': 'Число попыток доставки в секунду по результату обработки.',
    'Напоминания · ожидание выдачи или подтверждения': 'Сколько секунд самое старое ожидающее напоминание находится на каждом этапе.',
    'RAM · доступно': 'Объём памяти в байтах, который Linux может выделить приложениям с учётом освобождаемого кеша.',
    'Время работы сервера': 'Время с последней загрузки Linux. Падение показывает перезагрузку.',
    'Работающие Pod': 'Число Pod в фазе Running. Готовность отдельных приложений проверяйте по числу доступных реплик.',
    'Пространства имён': 'Число пространств имён Kubernetes.',
    'CPU · загрузка': 'Доля занятого процессорного времени по всем ядрам VM в процентах.',
    'RAM · используется': 'Доля физической памяти VM, которую Linux сейчас считает недоступной для новых приложений.',
    'Диск · занято': 'Доля занятого места на корневой файловой системе Linux в процентах.',
    'Очередь задач CPU · load average': 'Среднее число задач, готовых к выполнению или ожидающих I/O, за 1, 5 и 15 минут.',
    'Память · использовано и доступно': 'Объём используемой и доступной RAM VM в байтах.',
    'Диск · чтение и запись': 'Интенсивность дискового чтения и записи в байтах в секунду.',
    'Сеть · входящий и исходящий поток': 'Скорость приёма и передачи на сетевых интерфейсах VM в байтах в секунду.',
    'RAM по Pod · топ-8': 'Объём рабочей памяти для восьми Pod с наибольшим потреблением.',
    'Состояния Pod': 'Число Pod по фазам Kubernetes. Длительные Pending и Failed помогают найти проблему запуска.',
    'Недоступные экземпляры приложений': 'Сколько запрошенных реплик Deployment сейчас недоступно.',
    'Диск · среднее время операции': 'Среднее время чтения или записи на блочном устройстве в секундах.',
    'Соединения с базой': 'Число открытых клиентских подключений PostgreSQL.',
    'Кто использует RAM · топ-6': 'Шесть Pod с наибольшим текущим объёмом рабочей памяти.',
    'Что требует внимания': 'Срабатывающие оповещения Prometheus по названию и уровню.',
    'Соединения · все базы': 'Текущее число открытых подключений ко всем базам экземпляра PostgreSQL.',
    'Активные соединения · FinOps': 'Соединения с базой FinOps, которые сейчас выполняют запрос.',
    'Лимит соединений': 'Максимальное число обычных и служебных соединений по настройке PostgreSQL max_connections.',
    'Размер базы FinOps': 'Место на диске, занятое базой FinOps, в байтах.',
    'Состояния соединений': 'Количество соединений FinOps по состояниям PostgreSQL, включая активные и ожидающие.',
    'Транзакции · фиксация и откат': 'Число зафиксированных и откаченных транзакций PostgreSQL в секунду.',
    'Чтение из кеша · доля попаданий': 'Процент обращений к блокам, которые PostgreSQL обслужил из своего буферного кеша.',
    'Строки · чтение и изменение': 'Число строк в секунду по операциям базы. Резкие изменения помогают найти необычную нагрузку.',
    'Блокировки по типу': 'Число удерживаемых блокировок PostgreSQL по режиму совместимости.',
    'Взаимные блокировки за час': 'Сколько раз за час PostgreSQL разорвал цикл взаимного ожидания транзакций.',
}
LOKI = {'type': 'loki', 'uid': 'finops-loki'}



def variable(name, query):
    return {'name': name, 'label': {'namespace': 'Пространство имён', 'pod': 'Pod', 'service': 'Сервис'}[name], 'type': 'query', 'datasource': DS,
            'definition': query, 'query': {'query': query, 'refId': name},
            'refresh': 1, 'sort': 1, 'multi': True, 'includeAll': True, 'allValue': '.*',
            'current': {'text': 'All', 'value': '$__all'}}


def dashboard(slug, title, description, specs, variables=(), *, uid=None):
    panels = [{'id': 1, 'type': 'text', 'title': '', 'transparent': True,
               'gridPos': {'x': 0, 'y': 0, 'w': 24, 'h': 3},
               'options': {'mode': 'markdown', 'content': description}}]
    y, x = 3, 0
    stat_width = 6 if sum(s[0] == 'stat' for s in specs) % 4 == 0 else 8
    for spec in specs:
        kind, name, unit, queries, width, *rest = spec
        if kind == 'stat': width = stat_width
        extra = rest[0] if rest else {}
        height = 4 if kind == 'stat' else 8
        if x + width > 24:
            y += previous_height
            x = 0
        fields = {'unit': unit, 'min': 0, 'color': {'mode': 'palette-classic'},
                  'noValue': 'Нет измерений', 'thresholds': {'mode': 'absolute', 'steps': [{'color': 'blue', 'value': None}]}}
        if extra.get('negative'): fields.pop('min')
        if any('histogram_quantile' in q for q, _ in queries): fields['noValue'] = 'Нет трафика'
        if unit == 'percent': fields['max'] = 100
        if kind == 'stat' and unit == 'short': fields['decimals'] = 0
        if unit in ('percent', 'percentunit'): fields['decimals'] = 1
        if extra.get('health'):
            fields.update({'mappings': [{'type': 'value', 'options': {'0': {'text': 'Недоступно', 'color': 'red'}, '1': {'text': 'Работает', 'color': 'green'}}}],
                           'thresholds': {'mode': 'absolute', 'steps': [{'color': 'red', 'value': None}, {'color': 'green', 'value': 1}]}})
        if 'thresholds' in extra:
            fields['thresholds'] = {'mode': 'absolute', 'steps': [{'color': 'green', 'value': None}, {'color': 'orange', 'value': extra['thresholds'][0]}, {'color': 'red', 'value': extra['thresholds'][1]}]}
        options = {'tooltip': {'mode': 'multi', 'sort': 'desc'}, 'legend': {'displayMode': 'list', 'placement': 'bottom', 'calcs': []}}
        if kind == 'stat':
            fields['color'] = {'mode': 'thresholds'}
            options = {'reduceOptions': {'calcs': ['lastNotNull'], 'fields': '', 'values': False}, 'orientation': 'auto',
                       'textMode': 'auto', 'colorMode': 'value', 'graphMode': 'none', 'justifyMode': 'auto'}
        elif kind == 'timeseries':
            fields['custom'] = {'drawStyle': 'line', 'lineInterpolation': 'smooth', 'lineWidth': 2, 'fillOpacity': 8,
                                'showPoints': 'never', 'spanNulls': False, 'axisCenteredZero': False, 'axisSoftMax': 1}
        else:
            options = {'showHeader': True, 'cellHeight': 'sm', 'sortBy': [{'displayName': 'Проблема', 'desc': False}]}
        hint = extra.get('description', HINTS.get(name, ''))
        if extra.get('health') and not hint:
            hint = 'Работает — метрика доступности равна 1. Недоступно — 0. При отсутствии измерений проверьте сборщик метрик и состояние Pod.'
        elif not hint and unit == 'reqps':
            hint = 'Среднее число запросов в секунду за выбранное окно. Ноль при работающем сборщике означает отсутствие запросов.'
        elif not hint and unit == 'cores':
            hint = 'Использование CPU в ядрах: 1 соответствует одному полностью занятому ядру. Сравнивайте с лимитом контейнера и ресурсами сервера.'
        elif not hint and 'histogram_quantile' in queries[0][0]:
            hint = 'p50 — медиана; p95 и p99 — время, быстрее которого завершились 95% и 99% запросов. Меньше — лучше. Без трафика задержка не вычисляется.'
        if 'thresholds' in extra:
            hint += f" Предупреждение от {extra['thresholds'][0]}, высокий уровень от {extra['thresholds'][1]}."
        if kind == 'logs':
            options = {'showTime': True, 'showLabels': False, 'showLogDetails': True, 'wrapLogMessage': True,
                       'sortOrder': 'Descending', 'enableLogDetails': True}
        datasource = LOKI if kind == 'logs' else DS
        panel = {'id': len(panels) + 1, 'title': name, 'type': kind, 'datasource': datasource,
                 'description': hint.strip(), 'gridPos': {'x': x, 'y': y, 'w': width, 'h': height},
                 'fieldConfig': {'defaults': fields, 'overrides': []}, 'options': options,
                 'targets': [{'refId': chr(65+i), 'expr': q, 'legendFormat': legend, 'range': kind == 'timeseries', 'instant': kind != 'timeseries', 'format': 'table' if kind == 'table' else 'time_series',  'datasource': datasource} for i, (q, legend) in enumerate(queries)]}
        if kind == 'logs':
            panel['targets'] = [{'refId': chr(65+i), 'expr': q, 'datasource': LOKI, 'queryType': 'range'}
                                for i, (q, _) in enumerate(queries)]
        assert panel['description'], name
        if kind == 'table':
            panel['transformations'] = [{'id': 'organize', 'options': {'excludeByName': {'Time': True}, 'renameByName': {'alertname': 'Проблема', 'severity': 'Уровень', 'Value': 'Объектов'}}}]
        panels.append(panel)
        x += width
        previous_height = height
    operational_dashboards = ('finops-application', 'postgresql', 'finops-logs')
    tags = ['finops', 'application' if slug in operational_dashboards else 'platform']
    result = {'uid': uid or 'finops-' + slug, 'title': title, 'description': description, 'tags': tags,
              'timezone': 'browser', 'schemaVersion': 39, 'version': 1, 'editable': False, 'refresh': '30s',
              'time': {'from': 'now-1h', 'to': 'now'}, 'timepicker': {'refresh_intervals': ['30s', '1m', '5m']},
              'templating': {'list': list(variables)}, 'panels': panels,
              'links': [{'type': 'dashboards', 'title': 'Дашборды платформы', 'tags': ['finops'], 'asDropdown': True, 'includeVars': True, 'keepTime': True}]}
    (ROOT / 'dashboards' / (slug + '.json')).write_text(json.dumps(result, indent=2) + '\n', encoding='utf-8')


def stat(title, expr, unit='short', width=4, **kwargs):
    return ('stat', title, unit, [(expr, '')], width, kwargs)


def chart(title, unit, *queries, width=12, **kwargs):
    return ('timeseries', title, unit, queries, width, kwargs)


def main():
    (ROOT / 'dashboards').mkdir(exist_ok=True)
    dashboard('platform-overview', '01 Обзор платформы', 'Один сервер: доступность сервисов, запас ресурсов и поток запросов.', [
        stat('Сервер доступен', 'min(kube_node_status_condition{condition="Ready",status="true"})', health=True),
        stat('CPU · загрузка', CPU, 'percent', thresholds=(80, 90)),
        stat('RAM · занято', RAM, 'percent', thresholds=(80, 90)),
        stat('Диск · занято', DISK, 'percent', thresholds=(80, 90)),
        stat('Работающие Pod', 'sum(kube_pod_status_phase{phase="Running"})'),
        stat('Перезапуски за час', 'sum(increase(kube_pod_container_status_restarts_total[1h]))', thresholds=(1, 5)),
        stat('API · все экземпляры', f'min({UP})', health=True),
        stat('PostgreSQL', 'min(pg_up)', health=True),
        stat('Pod не готовы', 'sum(kube_pod_status_ready{condition="false"} * on(namespace,pod,uid) (kube_pod_status_phase{phase=~"Pending|Running|Unknown"} == 1))', thresholds=(1, 3)),
        stat('Активные проблемы', 'count(ALERTS{alertstate="firing",severity=~"warning|critical"}) or vector(0)', thresholds=(1, 3)),
        stat('Соединения с базой', 'sum(pg_stat_database_numbackends)'),
        chart('API · запросы и ошибки', 'reqps', (HTTP_RATE, 'Все запросы'), (f'sum(rate({API}{{status=~"5.."}}[$__rate_interval])) or {ZERO}', '5xx')),
        chart('API · время ответа p95', 's', (P95, 'p95'), description='p95: 95% запросов выполнились быстрее этого времени. Меньше — лучше. Если запросов нет, задержка не вычисляется.'),
        chart('Кто использует RAM · топ-6', 'bytes', ('topk(6, sum by(namespace,container) (container_memory_working_set_bytes{container!="",container!="POD",pod!=""}))', '{{namespace}} / {{container}}')),
        chart('Кто использует CPU · топ-6', 'cores', ('topk(6, sum by(namespace,container) (rate(container_cpu_usage_seconds_total{container!="",container!="POD",pod!=""}[$__rate_interval])))', '{{namespace}} / {{container}}')),
        ('table', 'Что требует внимания', 'short', [('count by(alertname,severity) (ALERTS{alertstate="firing",severity=~"warning|critical"}) or label_replace(vector(0), "alertname", "Нет активных предупреждений и критических ошибок", "", "")', '')], 12),
    ])
    dashboard('kubernetes-node', '02 Сервер и Kubernetes', 'Ресурсы сервера и состояние приложений. Выберите пространство имён или Pod, чтобы сузить поиск проблемы.', [
        stat('CPU · загрузка', CPU, 'percent', thresholds=(80, 90)), stat('RAM · доступно', 'sum(node_memory_MemAvailable_bytes)', 'bytes'),
        stat('Диск · занято', DISK, 'percent', thresholds=(80, 90)), stat('Время работы сервера', 'time() - max(node_boot_time_seconds)', 's'),
        stat('Работающие Pod', 'sum(kube_pod_status_phase{phase="Running",namespace=~"$namespace"})'),
        stat('Пространства имён', 'count(kube_namespace_created)'),
        chart('CPU · загрузка', 'percent', (CPU, 'CPU')), chart('Очередь задач CPU · load average', 'short', ('node_load1', '1 минута'), ('node_load5', '5 минут'), ('node_load15', '15 минут')),
        chart('Память · использовано и доступно', 'bytes', ('node_memory_MemAvailable_bytes', 'Доступно'), ('node_memory_MemTotal_bytes - node_memory_MemAvailable_bytes', 'Использовано')),
        chart('Диск · чтение и запись', 'Bps', ('sum(rate(node_disk_read_bytes_total{device!~"loop.*|ram.*"}[$__rate_interval]))', 'Чтение'), ('sum(rate(node_disk_written_bytes_total{device!~"loop.*|ram.*"}[$__rate_interval]))', 'Запись')),
        chart('Сеть · входящий и исходящий поток', 'Bps', ('sum(rate(node_network_receive_bytes_total{device=~"eth.*|en.*"}[$__rate_interval]))', 'Входящий'), ('sum(rate(node_network_transmit_bytes_total{device=~"eth.*|en.*"}[$__rate_interval]))', 'Исходящий')),
        chart('CPU по Pod · топ-8', 'cores', (f'topk(8, {PODCPU})', '{{pod}}')),
        chart('RAM по Pod · топ-8', 'bytes', (f'topk(8, {PODRAM})', '{{pod}}')),
        chart('Перезапуски за час', 'short', ('sum by(pod) (increase(kube_pod_container_status_restarts_total{namespace=~"$namespace",pod=~"$pod"}[1h]))', '{{pod}}')),
        chart('Состояния Pod', 'short', ('sum by(phase) (kube_pod_status_phase{namespace=~"$namespace",pod=~"$pod"})', '{{phase}}')),
        chart('Deployment · готовы и запрошены', 'short',
              ('kube_deployment_status_replicas_ready{namespace=~"$namespace"}', '{{namespace}} / {{deployment}} · готовы'),
              ('kube_deployment_spec_replicas{namespace=~"$namespace"}', '{{namespace}} / {{deployment}} · запрошены'),
              description='Готовые и запрошенные реплики каждого Deployment. Разница показывает, сколько реплик ещё не готовы.'),
        chart('StatefulSet · готовы и запрошены', 'short',
              ('kube_statefulset_status_replicas_ready{namespace=~"$namespace"}', '{{namespace}} / {{statefulset}} · готовы'),
              ('kube_statefulset_replicas{namespace=~"$namespace"}', '{{namespace}} / {{statefulset}} · запрошены'),
              description='Готовые и запрошенные реплики StatefulSet, включая базы данных.'),
        ('table', 'Контейнеры с ошибкой запуска', 'short',
         [('((kube_pod_container_status_waiting_reason{namespace=~"$namespace",pod=~"$pod",reason=~"CrashLoopBackOff|ImagePullBackOff|ErrImagePull|CreateContainerConfigError|CreateContainerError|RunContainerError|InvalidImageName"}) or (kube_pod_container_status_last_terminated_reason{namespace=~"$namespace",pod=~"$pod",reason="OOMKilled"} and on(namespace,pod,uid,container) (increase(kube_pod_container_status_restarts_total[1h]) > 0))) == 1', '')],
         24, {'description': 'Текущие ошибки запуска и контейнеры, у которых после завершения из-за нехватки памяти был перезапуск за последний час. Пустая таблица при работающем сборе означает, что таких ошибок нет.'}),
        chart('Недоступные экземпляры приложений', 'short', ('kube_deployment_status_replicas_unavailable{namespace=~"$namespace"}', '{{namespace}} / {{deployment}}')),
        chart('CPU · ожидание диска', 'percent', ('100 * avg(rate(node_cpu_seconds_total{mode="iowait"}[$__rate_interval]))', 'Ожидание I/O'), description='Высокое значение означает, что задачи ждут диск. Это может задерживать DNS, вход и проверки здоровья, даже когда CPU не занят вычислениями.'),
        chart('Диск · среднее время операции', 's', ('sum(rate(node_disk_read_time_seconds_total{device=~"sd.*|vd.*|nvme.*"}[$__rate_interval])) / clamp_min(sum(rate(node_disk_reads_completed_total{device=~"sd.*|vd.*|nvme.*"}[$__rate_interval])), 0.001)', 'Чтение'), ('sum(rate(node_disk_write_time_seconds_total{device=~"sd.*|vd.*|nvme.*"}[$__rate_interval])) / clamp_min(sum(rate(node_disk_writes_completed_total{device=~"sd.*|vd.*|nvme.*"}[$__rate_interval])), 0.001)', 'Запись')),
    ], [variable('namespace', 'label_values(kube_pod_info, namespace)'), variable('pod', 'label_values(kube_pod_info{namespace=~"$namespace"}, pod)')])
    dashboard('finops-application', '03 Приложение FinOps', 'Реальные запросы API без проверок здоровья. Параметры URL и содержимое запросов не записываются. При отсутствии трафика время ответа не вычисляется.', [
        stat('Доступные экземпляры API', f'sum({UP})'), stat('Запросы в секунду', HTTP_RATE, 'reqps'),
        stat('Запросы в обработке', 'sum(finops_http_requests_in_flight)'),
        stat('Ошибки сервера · 5xx/с', f'sum(rate({API}{{status=~"5.."}}[$__rate_interval])) or {ZERO}', 'reqps'),
        stat('Отклонённые запросы · 4xx/с', f'sum(rate({API}{{status=~"4.."}}[$__rate_interval])) or {ZERO}', 'reqps'),
        stat('Перезапуски за час', 'sum(increase(kube_pod_container_status_restarts_total{namespace="finops",container="finops-api"}[1h]))'),
        chart('Какие методы API вызывают', 'reqps', (f'sum by(method,route) (rate({API}[$__rate_interval]))', '{{method}} {{route}}')),
        chart('Ответы API по HTTP-коду', 'reqps', (f'sum by(status) (rate({API}[$__rate_interval]))', '{{status}}')),
        chart('Время ответа · p50 / p95 / p99', 's', *[(f'histogram_quantile({q}, sum by(le) (rate(finops_http_request_duration_seconds_bucket[$__rate_interval])))', label) for q,label in [(0.5,'p50'),(0.95,'p95'),(0.99,'p99')]]),
        chart('Доля ошибок сервера · 5xx', 'percent', (f'100 * (sum(rate({API}{{status=~"5.."}}[$__rate_interval])) or {ZERO}) / clamp_min(({HTTP_RATE}), 0.001)', '5xx / all')),
        chart('CPU процесса API', 'cores', ('rate(process_cpu_seconds_total{job="monitoring/finops-api"}[$__rate_interval])', '{{pod}}')),
        chart('RAM процесса API', 'bytes', ('process_resident_memory_bytes{job="monitoring/finops-api"}', '{{pod}}')),
        chart('Создание транзакций · результат запроса', 'reqps', *[(f'sum(rate({API}{{method="POST",route=~"/transactions|/bot/transactions",status=~"{status}"}}[$__rate_interval])) or {ZERO}', label) for status,label in [('2..','Приняты'),('[45]..','Отклонены')]], description='Результат HTTP-запроса на создание транзакции.'),
        chart('Доступность каждого экземпляра API', 'short', (UP, '{{pod}}')),
        chart('Время выполнения запросов к БД · p95', 's', ('histogram_quantile(0.95, sum by(le) (rate(finops_db_query_duration_seconds_bucket[$__rate_interval])))', 'p95')),
        chart('Авторизация и ограничения API', 'reqps',
              (f'sum(rate({API}{{status=~"401|403"}}[$__rate_interval])) or {ZERO}', '401 / 403'),
              (f'sum(rate({API}{{status="429"}}[$__rate_interval])) or {ZERO}', '429'),
              (f'sum(rate({API}{{route=~"/auth/miniapp/.*",status=~"4.."}}[$__rate_interval])) or {ZERO}', 'Mini App · 4xx')),
        chart('Возраст курсов валют', 's', ('time() - max(finops_fx_effective_timestamp_seconds > 0)', 'Возраст')),
        chart('Обновление курсов валют', 'ops', ('sum by(result) (rate(finops_fx_refresh_total[$__rate_interval]))', '{{result}}')),
        chart('Возраст проверки резервной копии', 's', ('time() - max(finops_backup_checked_timestamp_seconds)', 'Последняя проверка')),
        stat('Резервная копия · восстановление', 'min(finops_backup_restored)', health=True),
        stat('Зарегистрированные профили', 'max(finops_profiles_registered)'),
        stat('Регистрации · 24 часа', 'max(finops_profiles_registered_last_day)'),
        stat('Профили с действующей сессией', 'max(finops_profiles_with_active_session)',
             description='Уникальные профили с действующей сессией Web или Mini App.'),
        chart('CPU контейнеров FinOps', 'cores',
              ('sum by(pod) (rate(container_cpu_usage_seconds_total{namespace="finops",container=~"finops-api|finops-bot|finops-web"}[$__rate_interval]))', '{{pod}}')),
        chart('RAM контейнеров FinOps', 'bytes',
              ('sum by(pod) (container_memory_working_set_bytes{namespace="finops",container=~"finops-api|finops-bot|finops-web"})', '{{pod}}'),
              description='Рабочая память веба, API и Telegram-бота в байтах по каждому Pod.'),
        chart('Доступные реплики FinOps', 'short',
              ('kube_deployment_status_replicas_available{namespace="finops",deployment=~"finops-api|finops-bot|finops-web"}', '{{deployment}}'),
              description='Число доступных Kubernetes реплик веба, API и бота. Снижение до нуля требует проверки Pod и событий.'),
        chart('Telegram · входящие обновления', 'ops',
              ('sum(rate(finops_bot_updates_total[$__rate_interval]))', 'Обновления'),
              ('sum(rate(finops_bot_rate_limited_total[$__rate_interval]))', 'Ограничены')),
        chart('Telegram · ошибки воркера', 'ops',
              ('sum by(stage) (rate(finops_bot_processing_failures_total[$__rate_interval]))', '{{stage}}')),
        chart('Напоминания · исходы доставки', 'ops',
              ('sum by(result) (rate(finops_bot_reminder_total[$__rate_interval]))', '{{result}}')),
        chart('Напоминания · задержка после выдачи · p95', 's',
              ('histogram_quantile(0.95, sum by(le) (rate(finops_bot_reminder_delivery_duration_seconds_bucket[$__rate_interval])))', 'p95')),
        stat('Напоминания под защитой от дублей', 'max(finops_reminders_duplicate_guarded)',
             description='Активные напоминания, для которых повторная выдача исключена сохранённой заявкой.'),
        chart('Напоминания · ожидание выдачи или подтверждения', 's',
              ('max(finops_reminders_oldest_unclaimed_seconds)', 'Ожидание выдачи'),
              ('max(finops_reminders_oldest_unconfirmed_seconds)', 'Ожидание подтверждения')),
    ])
    edge='traefik_service_requests_total{service=~"$service"}'
    dashboard('edge-web', '04 Веб-трафик и HTTPS', 'Весь внешний трафик проходит через Traefik. Выберите сервис, чтобы проверить его нагрузку, ошибки и время ответа.', [
        stat('Сайты · проверка успешна', 'sum(probe_success{probe_group="homelab-web"})',
             description='Число адресов, вернувших ожидаемый ответ и доверенный TLS. Сравните с числом целей справа.'),
        stat('Сайты · целей мониторинга', 'count(up{probe_group="homelab-web"})',
             description='Число адресов, обнаруженных Prometheus. Включает адреса с неуспешной проверкой.'),
        stat('Цели без результатов проверки', 'count(up{probe_group="homelab-web"}) - sum(up{probe_group="homelab-web"})',
             description='Сколько адресов не получили результат от сборщика. Ошибка сбора отличается от отрицательного результата проверки сайта.'),
        ('table', 'HTTPS · доступность каждого адреса', 'short', [('probe_success{probe_group="homelab-web"}', '')],
         12, {'description': '1 — проверка с Linux прошла. 0 — неожиданный HTTP-статус, ошибка TLS, DNS или тайм-аут. Для TeamCity ожидается ответ 401 от защищённой страницы.'}),
        ('table', 'TLS · осталось дней', 'short', [('floor((probe_ssl_earliest_cert_expiry{probe_group="homelab-web"} - time()) / 86400)', '')],
         12, {'negative': True, 'description': 'Дней до ближайшего истечения сертификата в цепочке. Адрес отсутствует в таблице, если TLS не удалось проверить. Алерт срабатывает за 14 дней.'}),
        chart('HTTPS · время проверки', 's', ('probe_duration_seconds{probe_group="homelab-web"}', '{{instance}}'),
              description='Время проверки в секундах с учётом DNS, подключения, TLS и HTTP. Измеряется с Linux VM.'),
        chart('HTTPS · код ответа', 'short', ('probe_http_status_code{probe_group="homelab-web"}', '{{instance}}'),
              description='HTTP-статус первого ответа. 0 означает, что HTTP-ответ не получен. Переадресации проверяются на исходном адресе.'),
        stat('Входной шлюз доступен', 'min(up{job="monitoring/traefik"})', health=True),
        stat('Веб-запросы в секунду', f'sum(rate({edge}[$__rate_interval]))', 'reqps'),
        stat('Открытые веб-соединения', 'sum(traefik_open_connections{entrypoint=~"web|websecure"})'),
        stat('До истечения HTTPS-сертификата', 'min(traefik_tls_certs_not_after) - time()', 's', description='Остаток срока самого раннего HTTPS-сертификата. cert-manager продлевает сертификаты автоматически; меньше 7 дней требует проверки.'),
        stat('Конфигурация шлюза загружена', 'min(traefik_config_last_reload_success)', health=True),
        stat('HTTPS-запросы в секунду', 'sum(rate(traefik_entrypoint_requests_total{entrypoint="websecure"}[$__rate_interval]))', 'reqps'),
        chart('Трафик по сервисам', 'reqps', (f'sum by(service) (rate({edge}[$__rate_interval]))', '{{service}}')),
        chart('Ответы сервисов по HTTP-коду', 'reqps', (f'sum by(code) (rate({edge}[$__rate_interval]))', '{{code}}')),
        chart('Время ответа сервисов · p95', 's', ('histogram_quantile(0.95, sum by(le,service) (rate(traefik_service_request_duration_seconds_bucket{service=~"$service"}[$__rate_interval])))', '{{service}}')),
        chart('Ошибки сервисов · 5xx', 'reqps', ('sum by(service) (rate(traefik_service_requests_total{service=~"$service",code=~"5.."}[$__rate_interval])) or (0 * sum by(service) (rate(traefik_service_requests_total{service=~"$service"}[$__rate_interval])))', '{{service}}')),
        chart('Объём входящего и исходящего трафика', 'Bps', ('sum(rate(traefik_entrypoint_requests_bytes_total{entrypoint=~"web|websecure"}[$__rate_interval]))', 'Входящий'), ('sum(rate(traefik_entrypoint_responses_bytes_total{entrypoint=~"web|websecure"}[$__rate_interval]))', 'Исходящий')),
        chart('Соединения по точке входа', 'short', ('sum by(entrypoint) (traefik_open_connections{entrypoint=~"web|websecure"})', '{{entrypoint}}')),
    ], [variable('service', 'label_values(traefik_service_requests_total, service)')])
    pg='{datname="finops"}'
    dashboard('postgresql', '05 База данных PostgreSQL', 'Состояние PostgreSQL: соединения, нагрузка и блокировки. Тексты SQL и финансовые данные в метрики не попадают.', [
        stat('База данных доступна', 'min(pg_up)', health=True), stat('Соединения · все базы', 'sum(pg_stat_database_numbackends)'),
        stat('Активные соединения · FinOps', 'sum(pg_stat_activity_count{datname="finops",state="active"})'), stat('Лимит соединений', 'max(pg_settings_max_connections)'),
        stat('Размер базы FinOps', 'pg_database_size_bytes{datname="finops"}', 'bytes'), stat('Самая долгая транзакция', 'max(pg_stat_activity_max_tx_duration{datname="finops"})', 's', thresholds=(60,300)),
        chart('API · очередь подключений PostgreSQL', 'short',
              ('finops_db_pool{stat="requests_waiting"}', '{{pod}}'),
              description='Число запросов, ожидающих соединение PostgreSQL в пуле каждой реплики API. Устойчивый рост требует проверки базы, лимита пула и длительности запросов.'),
        chart('PostgreSQL · занятость соединений', 'percent',
              ('100 * sum(pg_stat_database_numbackends) / max(pg_settings_max_connections)', 'Занятость'),
              description='Доля лимита PostgreSQL, которую занимают текущие соединения всех баз.'),
        chart('Состояния соединений', 'short', (f'sum by(state) (pg_stat_activity_count{pg})', '{{state}}')),
        chart('Транзакции · фиксация и откат', 'ops', (f'sum(rate(pg_stat_database_xact_commit{pg}[$__rate_interval]))', 'Зафиксированы'), (f'sum(rate(pg_stat_database_xact_rollback{pg}[$__rate_interval]))', 'Отменены')),
        chart('Чтение из кеша · доля попаданий', 'percent', (f'100 * sum(rate(pg_stat_database_blks_hit{pg}[$__rate_interval])) / clamp_min(sum(rate(pg_stat_database_blks_hit{pg}[$__rate_interval])) + sum(rate(pg_stat_database_blks_read{pg}[$__rate_interval])), 0.001)', 'Попадания в кеш')),
        chart('Строки · чтение и изменение', 'ops', *[(f'sum(rate(pg_stat_database_tup_{suffix}{pg}[$__rate_interval]))', label) for suffix,label in [('returned','Чтение'),('inserted','Добавлено'),('updated','Обновлено'),('deleted','Удалено')]]),
        chart('Блокировки по типу', 'short', (f'sum by(mode) (pg_locks_count{pg})', '{{mode}}')),
        chart('Взаимные блокировки за час', 'short', (f'sum(increase(pg_stat_database_deadlocks{pg}[1h]))', 'Взаимные блокировки')),
    ])

    dashboard('finops-logs', 'Диагностика API и Telegram', 'Обезличенные диагностические записи FinOps. События доступны до 24 часов.', [
        ('logs', 'Ошибки API', '', [('{app="finops-api"} | json | status >= 500', '')], 24,
         {'description': 'Ответы API с кодом 5xx. Запись показывает шаблон маршрута, статус и идентификатор запроса без содержимого запроса.'}),
        ('logs', 'Ошибки и паузы Telegram-бота', '', [('{app="finops-bot"}', '')], 24,
         {'description': 'Разрешённые диагностические события Telegram-бота. Текст сообщений и финансовые записи не собираются.'}),
    ])
    teamcity='namespace="teamcity",deployment=~"teamcity-server|teamcity-agent|postgres|buildkitd"'
    containers='namespace="teamcity",container!="",container!="POD",image!=""'
    dashboard('teamcity-overview', 'TeamCity · сервер и агенты', 'Состояние сервера TeamCity, агента сборок, PostgreSQL и BuildKit по метрикам Kubernetes.', [
        chart('Доступные реплики TeamCity', 'short',
              ('kube_deployment_status_replicas_available{'+teamcity+'}', '{{deployment}}'),
              description='Сколько реплик каждого компонента Kubernetes считает доступными. Ноль означает, что компонент не готов.'),
        chart('Ожидаемые реплики TeamCity', 'short',
              ('kube_deployment_spec_replicas{'+teamcity+'}', '{{deployment}}'),
              description='Настроенное число реплик. Сравните с доступными, чтобы заметить недоступный сервер или агент.'),
        chart('CPU TeamCity по Pod', 'cores',
              ('sum by(pod) (rate(container_cpu_usage_seconds_total{'+containers+'}[$__rate_interval]))', '{{pod}}')),
        chart('RAM TeamCity по Pod', 'bytes',
              ('sum by(pod) (container_memory_working_set_bytes{'+containers+'})', '{{pod}}'),
              description='Рабочая память контейнеров TeamCity по Pod в байтах. Сравните потребление при сборках и в простое.'),
        chart('Перезапуски за час', 'short',
              ('sum by(pod) (increase(kube_pod_container_status_restarts_total{namespace="teamcity"}[1h]))', '{{pod}}')),
        chart('Состояния Pod', 'short',
              ('sum by(phase) (kube_pod_status_phase{namespace="teamcity"})', '{{phase}}')),
    ], uid='finops-teamcity-overview')


if __name__ == '__main__':
    main()

#!/usr/bin/env bash
# Run only disposable local containers. No external URL, network or credentials.
set -euo pipefail

if [[ $# != 2 || ! $1 =~ ^ghcr\.io/sniper541/finops-api:[0-9a-f]{40}$ || ! -d $2 ]]; then
    echo "Usage: $0 ghcr.io/sniper541/finops-api:<commit> <existing-report-directory>" >&2
    exit 2
fi
api_image=$1
report=$(realpath "$2")
if [[ -n $(find "$report" -mindepth 1 -maxdepth 1 -print -quit) ]]; then
    echo "The report directory must be empty" >&2
    exit 2
fi
source_dir=$(cd "$(dirname "$0")" && pwd)
k6_image=grafana/k6@sha256:a5ad6bc089a08d77c3ec49f3db8c6fa7a148e4073efcac44c675dbaf3568d8e1
prefix=finops-load-$(date -u +%s)-$$
pg=$prefix-db
api=$prefix-api
client=$prefix-k6
volume=$prefix-disk
password=synthetic-local-benchmark-only

cleanup() {
    docker logs --tail 100 "$api" >"$report/api.log" 2>&1 || true
    docker rm -f "$client" "$api" "$pg" >/dev/null 2>&1 || true
    docker volume rm "$volume" >/dev/null 2>&1 || true
}
trap cleanup EXIT
trap 'exit 130' INT
trap 'exit 143' TERM
docker image inspect "$api_image" "$k6_image" postgres:16 >/dev/null
docker volume create "$volume" >/dev/null
docker run -d --name "$pg" --network none --cpus .50 --memory 512m \
    --mount "type=volume,source=$volume,target=/var/lib/postgresql/data" \
    -e POSTGRES_DB=finops_test -e POSTGRES_USER=finops_test -e POSTGRES_PASSWORD="$password" \
    postgres:16 -c listen_addresses=127.0.0.1 >/dev/null

db() {
    docker exec "$pg" psql -X -U finops_test -d finops_test -v ON_ERROR_STOP=1 "$@"
}
for _ in $(seq 1 30); do
    if docker exec "$pg" pg_isready -h 127.0.0.1 -U finops_test >/dev/null; then break; fi
    sleep 1
done
db -q -c 'CREATE ROLE finops_runtime NOLOGIN' \
    -c "CREATE ROLE finops_load LOGIN PASSWORD '$password' IN ROLE finops_runtime"
database=(--network "container:$pg" -e POSTGRES_HOST=127.0.0.1 -e POSTGRES_DB=finops_test -e POSTGRES_PASSWORD="$password")
docker run --rm --cpus .25 --memory 256m "${database[@]}" -e POSTGRES_USER=finops_test \
    "$api_image" alembic upgrade head >"$report/migration.log" 2>&1
# Legacy ledger grants predate the migrations that manage the rest of the runtime ACL.
db -q -c 'GRANT SELECT ON users, user_settings, categories, transactions TO finops_runtime' \
    -c 'GRANT UPDATE (name) ON categories TO finops_runtime' \
    -c 'GRANT INSERT ON transactions TO finops_runtime' \
    -c 'GRANT USAGE ON SEQUENCE transactions_id_seq TO finops_runtime'
docker run --rm --cpus .25 --memory 256m "${database[@]}" \
    -v "$source_dir/seed.py:/seed.py:ro" -e PYTHONPATH=/app "$api_image" python /seed.py
docker run -d --name "$api" --cpus .25 --memory 256m "${database[@]}" -e POSTGRES_USER=finops_load \
    -e FINOPS_NATIVE_LOGIN=enabled -e FINOPS_NATIVE_PASSWORD_ONLY=enabled \
    -e FINOPS_NATIVE_WEB_ORIGIN=https://load.finops.test "$api_image" >/dev/null

for _ in $(seq 1 30); do
    if docker exec "$api" python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/health/ready', timeout=2).close()" >/dev/null 2>&1; then
        break
    fi
    sleep 1
done
offset=0
for users in 1 4 8 16 24; do
    started=$(date -u +%Y-%m-%dT%H:%M:%SZ)
    docker run --rm --name "$client" --network "container:$pg" --cpus .25 --memory 192m \
        -e FINOPS_LOAD_USERS="$users" -e FINOPS_LOAD_OFFSET="$offset" \
        -v "$source_dir/load.js:/load.js:ro" \
        "$k6_image" run --quiet /load.js >"$report/$users.json" 2>"$report/$users.log" &
    load_pid=$!
    for _ in $(seq 1 100); do
        if rg -q BENCHMARK_READY "$report/$users.log"; then break; fi
        if ! kill -0 "$load_pid" 2>/dev/null; then break; fi
        sleep 1
    done
    if ! rg -q BENCHMARK_READY "$report/$users.log"; then
        cat "$report/$users.log" >&2
        exit 1
    fi
    LC_ALL=C iostat -c -dx -y -o JSON 1 10 >"$report/$users.iostat.json" &
    io_pid=$!
    while kill -0 "$load_pid" 2>/dev/null; do
        db -At -c "SELECT count(*), count(*) FILTER (WHERE state = 'active'), count(*) FILTER (WHERE wait_event_type = 'Lock') FROM pg_stat_activity WHERE usename = 'finops_load'" >>"$report/$users.connections.tsv"
        docker stats --no-stream --format '{{.Name}} {{.CPUPerc}} {{.MemUsage}} {{.BlockIO}}' "$api" "$pg" >>"$report/$users.resources.txt"
    done
    wait "$load_pid"
    wait "$io_pid"
    docker logs --since "$started" "$api" 2>&1 | python3 -c '
import collections
import json
import sys
statuses = collections.Counter()
for line in sys.stdin:
    if line.startswith("{"):
        entry = json.loads(line)
        if entry.get("event") == "http_request":
            statuses[entry["status"]] += 1
print(json.dumps(statuses, sort_keys=True))
' >"$report/$users.api-statuses.json"
    cat "$report/$users.json"
    offset=$((offset + users))
done

docker restart --time 5 "$api" >/dev/null
for _ in $(seq 1 20); do
    if docker exec "$api" python -c "from urllib.request import urlopen; urlopen('http://127.0.0.1:8000/health/ready', timeout=2).close()" >/dev/null 2>&1; then
        db -At -c 'SELECT count(*) FROM transactions' >"$report/persisted-entries.txt"
        python3 - "$report" <<'VALIDATE'
import json
from pathlib import Path
import sys

report = Path(sys.argv[1])
stages = [json.loads((report / f"{n}.json").read_text()) for n in (1, 4, 8, 16, 24)]
if any(not stage["requests"] or stage["error_rate"] is None for stage in stages):
    raise SystemExit("Incomplete benchmark")
expected = sum(stage["successful_writes"] for stage in stages)
persisted = int((report / "persisted-entries.txt").read_text())
if not expected or persisted != expected:
    raise SystemExit(f"Ledger mismatch after API restart: {persisted} != {expected}")
print(f"Verified {persisted} persisted ledger entries after API restart")
VALIDATE
        exit 0
    fi
    sleep 1
done
exit 1

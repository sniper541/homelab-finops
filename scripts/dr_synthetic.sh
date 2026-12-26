#!/usr/bin/env bash
# Synthetic DR drill only. No cluster calls, host mounts or published ports.
set -euo pipefail
umask 077
source_id=''
restore_id=''
tmp=$(mktemp -d)
cleanup() {
  for id in "$source_id" "$restore_id"; do
    if [[ -n "$id" ]]; then docker stop -t 3 "$id" >/dev/null || true; fi
  done
  gpgconf --homedir "$tmp" --kill gpg-agent || true
  python3 -c 'import shutil,sys;shutil.rmtree(sys.argv[1])' "$tmp"
}
trap cleanup EXIT
start_db() {
  docker run --pull=never --rm -d --network none --cpus=0.5 --memory=192m \
    --tmpfs /var/lib/postgresql/data:rw,size=96m \
    -e POSTGRES_PASSWORD -e POSTGRES_DB=dr_fixture postgres:17-alpine
}
ready() {
  for attempt in {1..60}; do
    if docker exec "$1" pg_isready -U postgres -h 127.0.0.1 -d dr_fixture >/dev/null; then return; fi
    sleep 1
  done
  return 1
}
sql() {
  docker exec -i "$1" psql -X -U postgres -d dr_fixture -qAt -v ON_ERROR_STOP=1
}
export POSTGRES_PASSWORD="$(openssl rand -hex 24)"
key=$(openssl rand -hex 32)
crypt() {
  gpg --homedir "$tmp" --batch --quiet --pinentry-mode loopback --no-symkey-cache \
    --passphrase-fd 3 "$@" 3<<<"$key"
}
source_id=$(start_db)
ready "$source_id"
sql "$source_id" <<'SQL'
CREATE TABLE ledger (id bigint PRIMARY KEY, amount numeric(14,2) NOT NULL);
INSERT INTO ledger SELECT i, i::numeric/100 FROM generate_series(1,1000) AS i;
SQL
check="SELECT count(*),sum(amount),min(id),max(id) FROM ledger"
before=$(sql "$source_id" <<<"$check")
[[ "$before" == "1000|5005.00|1|1000" ]]
docker exec "$source_id" pg_dump -U postgres -Fc dr_fixture |
  crypt --symmetric --cipher-algo AES256 --output "$tmp/fixture.gpg"
sha256sum "$tmp/fixture.gpg" > "$tmp/checksum"
sha256sum -c --status "$tmp/checksum"
start=$SECONDS
restore_id=$(start_db)
ready "$restore_id"
crypt --decrypt "$tmp/fixture.gpg" | docker exec -i "$restore_id" pg_restore \
  --single-transaction --exit-on-error -U postgres -d dr_fixture
after=$(sql "$restore_id" <<<"$check")
[[ "$before" == "$after" ]]
echo "PASS synthetic rows=1000 checksum=ok restore_seconds=$((SECONDS-start))"

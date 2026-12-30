#!/usr/bin/env bash
set -euo pipefail

production() {
  kubectl --kubeconfig="$HOME/.kube/config" -n finops "$@"
}

sql() {
  docker exec -i "$container" psql -X -qAt -v ON_ERROR_STOP=1 -v VERBOSITY=sqlstate -U finops -d "$@"
}

case "$1" in
  image)
    production get pod postgres-0 -o 'jsonpath={.status.containerStatuses[0].imageID}'
    ;;
  roles)
    production exec postgres-0 -- sh -ec '
      exec pg_dumpall --no-role-passwords --roles-only -U "$POSTGRES_USER"
    '
    ;;
  database)
    production exec postgres-0 -- sh -ec '
      exec pg_dump --format=custom --lock-wait-timeout=5s -U "$POSTGRES_USER" --dbname=finops
    '
    ;;
  config)
    cd "$(dirname "$0")/.."
    git archive --format=zip HEAD -- \
      applications/backend/*.yaml applications/bot/*.yaml applications/nginx/*.yaml applications/web/*.yaml \
      infrastructure/argocd infrastructure/cert-manager \
      infrastructure/postgres/service.yaml infrastructure/postgres/statefulset.yaml \
      infrastructure/postgres/finops-api-runtime.sql \
      infrastructure/observability/dashboards infrastructure/observability/resources \
      infrastructure/observability/grafana-values.yaml infrastructure/observability/kustomization.yaml \
      infrastructure/observability/kube-prometheus-stack-values.yaml
    ;;
  grafana)
    exec "$(dirname "$0")/backup_grafana.sh" capture
    ;;
  verify-grafana)
    exec "$(dirname "$0")/backup_grafana.sh" verify
    ;;
  restore)
    [[ "$#" -ge 2 && "$#" -le 3 && "$2" =~ ^docker\.io/library/postgres@sha256:[a-f0-9]{64}$ ]]
    phase=read
    trap 'printf "FINOPS_RESTORE_PHASE=%s\n" "$phase" >&2' ERR
    IFS= read -r roles
    phase=container
    container=$(docker run --rm --detach --pull=never --network=none --cpus=1 --memory=1g \
      --tmpfs /var/lib/postgresql/data:rw,nosuid,nodev,size=2g \
      -e POSTGRES_USER=finops -e POSTGRES_DB=postgres -e POSTGRES_HOST_AUTH_METHOD=trust "$2")
    api_container=
    trap 'if [[ -n "$api_container" ]]; then docker stop -t 2 "$api_container" >/dev/null; fi
          docker stop -t 2 "$container" >/dev/null' EXIT
    phase=startup
    timeout 60 bash -c '
      until docker exec "$1" pg_isready -q -h 127.0.0.1 -U finops; do sleep 1; done
    ' _ "$container"
    phase=roles
    printf '%s' "$roles" | base64 --decode | awk '
      $0 == "CREATE ROLE finops;" { bootstrap++; next }
      { print }
      END { if (bootstrap != 1) exit 1 }
    ' | sql postgres >/dev/null
    phase=database
    docker exec -i "$container" pg_restore --exit-on-error --create -U finops -d postgres
    phase=checks
    sql finops <<'SQL'
DO $$
DECLARE
  quarantined integer;
BEGIN
  IF (SELECT count(*) FROM public.alembic_version) <> 1
     OR EXISTS (SELECT FROM pg_constraint WHERE connamespace = 'public'::regnamespace AND NOT convalidated) THEN
    RAISE EXCEPTION 'Invalid restored schema';
  END IF;
  PERFORM exchange_rate, rate_observed_at, rate_source FROM public.transfers;
  PERFORM id, next_due, remind_days FROM public.recurring_rules;
  PERFORM claimed_at, sent_at FROM public.recurring_reminders;
  DELETE FROM public.miniapp_sessions;
  DELETE FROM public.native_auth_sessions;
  IF EXISTS (SELECT FROM public.miniapp_sessions) OR EXISTS (SELECT FROM public.native_auth_sessions) THEN
    RAISE EXCEPTION 'Restored sessions were not revoked';
  END IF;
  -- Quarantine due notifications in the isolated database. Keep their claim
  -- rows so another delivery pass cannot send them.
  LOOP
    SELECT count(*) INTO quarantined FROM public.claim_recurring_reminders();
    EXIT WHEN quarantined = 0;
  END LOOP;
  IF EXISTS (SELECT FROM public.claim_recurring_reminders()) THEN
    RAISE EXCEPTION 'Restored reminder can still be claimed';
  END IF;
END $$;
SELECT version_num FROM public.alembic_version;
SQL
    if [[ "$#" == 3 && "$3" == with-api ]]; then
      phase=api
      api_image=$(production get deployment finops-api -o 'jsonpath={.spec.template.spec.containers[0].image}')
      [[ "$api_image" =~ ^ghcr\.io/sniper541/finops-api:[a-f0-9]{40}$ ]]
      sql finops >/dev/null <<'SQL'
CREATE ROLE finops_dr_probe LOGIN;
GRANT finops_runtime TO finops_dr_probe;
SQL
      api_container=$(docker run --rm --detach --pull=never --network "container:$container"         --cpus=1 --memory=256m --read-only --tmpfs /tmp:rw,nosuid,nodev,size=16m         -e POSTGRES_HOST=127.0.0.1 -e POSTGRES_USER=finops_dr_probe -e POSTGRES_PASSWORD=isolated-trust         "$api_image")
      docker exec "$api_container" python -c '
import time
from urllib.error import HTTPError, URLError
from urllib.request import urlopen

base = "http://127.0.0.1:8000"
deadline = time.monotonic() + 30
while True:
    try:
        with urlopen(base + "/health/ready", timeout=2) as ready:
            assert ready.status == 200
        break
    except (OSError, URLError):
        if time.monotonic() >= deadline:
            raise
        time.sleep(0.5)

try:
    urlopen(base + "/wallets", timeout=2).close()
except HTTPError as error:
    if error.code != 401:
        raise
else:
    raise RuntimeError("Protected endpoint accepted an anonymous request")
'
      printf 'api-ok\n'
    fi
    ;;
  status)
    case "$2" in
      success) restored=true ;;
      failure) restored=false ;;
      *) exit 2 ;;
    esac
    production exec postgres-0 -- sh -ec '
      exec psql -X -q -v ON_ERROR_STOP=1 -U "$POSTGRES_USER" -d finops         -c "INSERT INTO public.backup_checks (checked_at, restored) VALUES (now(), $1)"
    ' -- "$restored"
    ;;
  *) exit 2 ;;
esac

#!/usr/bin/env bash
set -euo pipefail

image=docker.io/library/python@sha256:78387bc3881b8273120a12ebe6c1ab22b018ccc2c9adf565ae1ac9b536e184ea
case "$1" in
  capture)
    # Mount the existing volume read-only. SQLite creates the consistent copy
    # in RAM while Grafana continues serving traffic.
    pod=finops-grafana-backup-$(date -u +%s)-$$
    k=(kubectl --kubeconfig="$HOME/.kube/config" -n monitoring)
    trap '"${k[@]}" delete pod "$pod" --ignore-not-found --wait=false >/dev/null' EXIT
    "${k[@]}" create -f - >/dev/null <<YAML
apiVersion: v1
kind: Pod
metadata:
  name: $pod
  labels:
    app: finops-grafana-backup
spec:
  restartPolicy: Never
  activeDeadlineSeconds: 240
  automountServiceAccountToken: false
  enableServiceLinks: false
  securityContext:
    runAsNonRoot: true
    runAsUser: 472
    runAsGroup: 472
    fsGroup: 472
    seccompProfile:
      type: RuntimeDefault
  containers:
    - name: sqlite
      image: $image
      command: [sleep, "240"]
      securityContext:
        allowPrivilegeEscalation: false
        readOnlyRootFilesystem: true
        capabilities:
          drop: [ALL]
      resources:
        requests:
          cpu: 20m
          memory: 32Mi
        limits:
          cpu: 300m
          memory: 256Mi
      volumeMounts:
        - name: grafana
          mountPath: /source
          readOnly: true
        - name: scratch
          mountPath: /scratch
  volumes:
    - name: grafana
      persistentVolumeClaim:
        claimName: grafana
        readOnly: true
    - name: scratch
      emptyDir:
        medium: Memory
        sizeLimit: 128Mi
YAML
    "${k[@]}" wait --for=condition=Ready "pod/$pod" --timeout=150s >/dev/null
    "${k[@]}" exec -i "$pod" -- python3 - <<'PY'
import shutil
import sqlite3
import sys
import time
from contextlib import closing

deadline = time.monotonic() + 35

def limit_backup(status, remaining, total):
    if time.monotonic() > deadline:
        raise TimeoutError("Grafana SQLite backup timed out")

with closing(sqlite3.connect("file:/source/grafana.db?mode=ro", uri=True, timeout=3)) as source:
    with closing(sqlite3.connect("/scratch/grafana.db")) as copy:
        source.backup(copy, pages=128, progress=limit_backup, sleep=0.1)
        if copy.execute("PRAGMA quick_check").fetchall() != [("ok",)]:
            raise RuntimeError("Grafana backup failed SQLite consistency check")

with open("/scratch/grafana.db", "rb") as copy:
    shutil.copyfileobj(copy, sys.stdout.buffer)
PY
    ;;
  verify)
    docker run --rm -i --pull=never --network=none --cpus=1 --memory=256m \
      --read-only --tmpfs /scratch:rw,nosuid,nodev,size=128m "$image" python3 -c '
import shutil
import sqlite3
import sys
from contextlib import closing

with open("/scratch/grafana.db", "wb") as saved:
    shutil.copyfileobj(sys.stdin.buffer, saved)
with closing(sqlite3.connect("file:/scratch/grafana.db?mode=ro", uri=True)) as restored:
    if restored.execute("PRAGMA integrity_check").fetchall() != [("ok",)]:
        raise RuntimeError("Restored Grafana SQLite file failed integrity check")
    for table in ("dashboard", "data_source", "user", "migration_log"):
        restored.execute(f"SELECT count(*) FROM {table}").fetchone()
print("grafana-ok")
'
    ;;
  *) exit 2 ;;
esac

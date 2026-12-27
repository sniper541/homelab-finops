"""Check the active Shamir file audit without reading event contents."""
import argparse
import subprocess

TARGET = ["kubectl", "--kubeconfig=/home/sniper541/.kube/config", "-n", "vault",
          "exec", "-i", "vault-shamir-0", "-c", "vault", "--"]
AUTO = False
LIMIT = 64 * 1024 * 1024

# One exec pins all checks and the signal to the same container. Never follow
# a replacement pod, a symlink, an arbitrary pathname or a plugin process.
SCRIPT = r"""
set -eu
umask 077
cd /vault/data
log=audit.json
test -f "$log" && test ! -L "$log" || exit 10
test "$(stat -c %a "$log")" = 600 || exit 11
pid=$(ps -o pid,comm,args | awk '$2=="vault" && $3=="vault" && $4=="server" {print $1}')
case "$pid" in ''|*[!0-9]*) exit 12;; esac
holds() {
    for fd in /proc/"$pid"/fd/*; do
        if [ "$fd" -ef "$1" ]; then return 0; fi
    done
    return 1
}
holds "$log" || exit 13
size=$(stat -c %s "$log")
printf 'Active Vault audit verified, bytes=%s\n' "$size"
if [ "$size" -lt "$1" ]; then exit 0; fi
if [ "$2" != rotate ]; then echo 'Rotation threshold reached' >&2; exit 14; fi
archive="audit-$(date -u +%Y%m%dT%H%M%SZ).json"
for f in "$archive" "$archive.gz"; do
    test ! -e "$f" && test ! -L "$f" || exit 15
done
# Reserve room for a second copy and avoid competing with Raft at low space.
free_kib=$(df -Pk . | awk 'END{print $4}')
test "$free_kib" -gt "$((size / 1024 + 1048576))" || exit 16
mv -n "$log" "$archive"
test -f "$archive" && test ! -e "$log" && holds "$archive" || exit 17
kill -HUP "$pid"
for i in $(seq 1 20); do
    if [ -f "$log" ] && [ ! -L "$log" ] && holds "$log" && ! holds "$archive"; then
        test "$(stat -c %a "$log")" = 600 || exit 18
        gzip "$archive"
        echo 'Vault reopened audit, closed segment compressed'
        exit 0
    fi
    sleep 1
done
echo 'Vault audit reopen unconfirmed, segment retained' >&2
exit 19
"""


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--check", action="store_true", help="Only inspect the active file")
    args = parser.parse_args()
    mode = "rotate" if AUTO and not args.check else "check"
    cmd = ["sh", "-s", "--", str(LIMIT), mode]
    if mode == "rotate":
        cmd = ["flock", "-n", "/tmp/finops-audit.lock", *cmd]
    result = subprocess.run(TARGET + cmd, input=SCRIPT, text=True, timeout=120)
    raise SystemExit(result.returncode)


if __name__ == "__main__":
    main()

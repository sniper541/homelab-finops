"""Write a verified, Stalwart-encrypted RocksDB snapshot to standard output."""

import base64
from datetime import datetime, timezone
import fcntl
import json
from pathlib import Path
import re
import select
import signal
import subprocess
import sys
import time
from urllib.request import build_opener, ProxyHandler, Request

KUBECONFIG = Path.home() / ".kube/config"
KUBECTL = ["kubectl", "--kubeconfig", str(KUBECONFIG), "-n", "finops-mail"]
POD = "finops-mail-0"
MAX_STORE_KIB = 384 * 1024
OPENER = build_opener(ProxyHandler({}))


def kubectl(*args):
    return subprocess.check_output(
        [*KUBECTL, *args], stderr=subprocess.DEVNULL, timeout=30
    )


def capture():
    size = int(kubectl("exec", POD, "--", "du", "-sk", "/var/lib/stalwart").split()[0])
    if size > MAX_STORE_KIB:
        raise RuntimeError("Mail store is too large for the current snapshot staging volume")
    password = kubectl(
        "get", "secret", "finops-mail-administrator", "-o", "jsonpath={.data.password}"
    )
    auth = base64.b64encode(b"mail-admin@sniper541.com:" + base64.b64decode(password)).decode()

    with subprocess.Popen(
        [*KUBECTL, "port-forward", "--address=127.0.0.1", f"pod/{POD}", ":8080"],
        stdout=subprocess.PIPE,
        stderr=subprocess.DEVNULL,
    ) as forward:
        try:
            if not select.select([forward.stdout], [], [], 12)[0]:
                raise RuntimeError("Mail management port forward timed out")
            match = re.match(rb"Forwarding from 127\.0\.0\.1:(\d+) -> 8080", forward.stdout.readline())
            if not match:
                raise RuntimeError("Mail management port forward failed")
            capture_snapshot(int(match[1]), auth)
        finally:
            forward.terminate()
            forward.wait(timeout=5)


def capture_snapshot(port, auth):
    def jmap(method, args):
        request = Request(
            f"http://127.0.0.1:{port}/jmap/",
            data=json.dumps({
                "using": ["urn:ietf:params:jmap:core", "urn:stalwart:jmap"],
                "methodCalls": [[method, args, "backup"]],
            }).encode(),
            headers={"Authorization": f"Basic {auth}", "Content-Type": "application/json"},
        )
        with OPENER.open(request, timeout=15) as response:
            result_method, result, _ = json.load(response)["methodResponses"][0]
        if result_method != method or any(result.get(key) for key in ("notCreated", "notUpdated")):
            raise RuntimeError(f"Stalwart rejected {method}")
        return result

    def set_target(target):
        jmap("x:DataRetention/set", {"update": {"singleton": {"backupTarget": target}}})
        jmap("x:Action/set", {"create": {"reload": {"@type": "ReloadSettings"}}})

    config = jmap("x:DataRetention/get", {"ids": ["singleton"]})["list"][0]
    target = config["backupTarget"]
    if target != {"@type": "Disabled"} or not config.get("backupEncryptionKey") or config.get("backupVerify") != "full":
        raise RuntimeError("Expected disabled automatic backups with encryption and full verification configured")

    path = kubectl("exec", POD, "--", "mktemp", "-d", "/tmp/finops-mail.XXXXXXXX").decode().strip()
    if not re.fullmatch(r"/tmp/finops-mail\.[A-Za-z0-9]{8}", path):
        raise RuntimeError("Unexpected snapshot staging path")
    try:
        try:
            set_target({"@type": "FileSystem", "path": path})
            due = datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")
            task = jmap("x:Task/set", {"create": {"snapshot": {
                "@type": "StoreMaintenance",
                "maintenanceType": "backup",
                "status": {"@type": "Pending", "due": due},
            }}})["created"]["snapshot"]["id"]
            deadline = time.monotonic() + 180
            while time.monotonic() < deadline:
                pending = jmap("x:Task/get", {"ids": [task]})["list"]
                if not pending:
                    break
                if pending[0]["status"]["@type"] != "Pending":
                    raise RuntimeError("Stalwart backup task did not complete successfully")
                time.sleep(2)
            else:
                raise RuntimeError("Stalwart backup task timed out")
        finally:
            set_target(target)
        manifests = kubectl("exec", POD, "--", "find", path, "-name", "manifest.json").decode().splitlines()
        if len(manifests) != 1:
            raise RuntimeError("Expected one completed mail snapshot")
        manifest = manifests[0]
        name = manifest.removeprefix(path + "/").removesuffix("/manifest.json")
        if not re.fullmatch(r"backup-\d{8}T\d{6}Z", name):
            raise RuntimeError("Unexpected mail snapshot name")
        if not json.loads(kubectl("exec", POD, "--", "cat", manifest)).get("key"):
            raise RuntimeError("Mail snapshot is missing encryption metadata")
        subprocess.run(
            [*KUBECTL, "exec", POD, "--", "tar", "-C", path, "-cf", "-", name],
            stderr=subprocess.DEVNULL, check=True, timeout=120,
        )
    finally:
        kubectl("exec", POD, "--", "rm", "-rf", path)


def cancel_snapshot(_signum, _frame):
    raise RuntimeError("Mail snapshot interrupted")


if __name__ == "__main__":
    signal.signal(signal.SIGHUP, cancel_snapshot)
    signal.signal(signal.SIGTERM, cancel_snapshot)
    try:
        with KUBECONFIG.open("rb") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            capture()
    except RuntimeError as error:
        sys.exit(str(error))
    except Exception as error:
        sys.exit(f"Mail snapshot failed ({type(error).__name__})")

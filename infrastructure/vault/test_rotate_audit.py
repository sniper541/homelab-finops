"""Exercise the same shell procedure in a disposable directory with a fake writer."""
from pathlib import Path
import subprocess
import tempfile
import unittest

from rotate_audit import SCRIPT


class Rotation(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.directory = Path(tmp.name)
        self.log = self.directory / "audit.json"
        self.log.write_bytes(b"fixture")
        self.log.chmod(0o600)

    def simulate(self, mode="check", threshold=1, reopen=True, owner=True):
        script = SCRIPT.replace("cd /vault/data", "exec 7<>audit.json" if owner else ":")
        script = script.replace(next(s for s in script.splitlines() if s.startswith("pid=")), "pid=$$")
        mock = "exec 7>&-; exec 7<>audit.json" if reopen else ":"
        script = script.replace('kill -HUP "$pid"', mock).replace("sleep 1", ":")
        assert "kill -" not in script and "/vault/data" not in script
        return subprocess.run(["sh", "-s", "--", str(threshold), mode], input=script,
                              cwd=self.directory, text=True, capture_output=True).returncode

    def test_check(self):
        self.assertEqual(self.simulate(), 14)
        self.assertEqual(self.simulate("rotate", 1024), 0)
        self.assertEqual(self.log.read_bytes(), b"fixture")

    def test_not_held(self):
        self.assertEqual(self.simulate("rotate", owner=False), 13)
        self.assertTrue(self.log.exists())

    def test_mode(self):
        self.log.chmod(0o644)
        self.assertEqual(self.simulate("rotate"), 11)

    def test_reopen(self):
        import gzip
        self.assertEqual(self.simulate("rotate"), 0)
        self.assertEqual(self.log.stat().st_size, 0)
        archive, = self.directory.glob("audit-*.json.gz")
        self.assertEqual(gzip.decompress(archive.read_bytes()), b"fixture")

    def test_failed_reopen(self):
        self.assertEqual(self.simulate("rotate", reopen=False), 19)
        archive, = self.directory.glob("audit-*.json")
        self.assertEqual(archive.read_bytes(), b"fixture")

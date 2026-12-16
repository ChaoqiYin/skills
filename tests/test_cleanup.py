import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

SCRIPT = Path(__file__).resolve().parents[1] / "plugins/bottack/skills/cleanup/scripts/resources.py"


class CleanupTests(unittest.TestCase):
    def invoke(self, *args, fails=False):
        result = subprocess.run([sys.executable, SCRIPT, "--project", self.root, *args],
                                capture_output=True, text=True)
        if fails:
            self.assertNotEqual(result.returncode, 0)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.assertEqual(self.invoke("list"), [])
        self.assertFalse((self.root / ".bottack").exists())
        record = self.invoke("init", "task")
        self.run_dir = Path(record["directory"])
        self.key = (record["run"], "task", "v1")
        self.cache = self.run_dir / "cache"
        self.flags = ("--accepted", "--apply")

    def test_lifecycle(self):
        (self.cache / "data").write_bytes(b"abc")
        evidence = self.run_dir / "evidence" / "video"
        evidence.write_bytes(b"video")
        self.invoke("clean", *self.key, "cache", *self.flags, fails=True)
        self.invoke("seal", *self.key)
        self.assertEqual(self.invoke("clean", *self.key, "cache")["bytes"], 3)
        self.invoke("clean", *self.key, "cache", "--apply", fails=True)
        self.assertTrue(self.cache.exists())
        self.invoke("clean", *self.key, "cache", *self.flags)
        self.assertFalse(self.cache.exists())
        self.assertIn("skipped", self.invoke("clean", *self.key, "cache", *self.flags))
        self.invoke("clean", *self.key, "evidence", *self.flags, fails=True)
        self.assertEqual(evidence.read_bytes(), b"video")
        self.assertEqual(len(self.invoke("list")), 1)
        self.invoke("clean", *self.key, "evidence", *self.flags, "--archived")
        self.assertFalse(evidence.exists())
        self.assertEqual(self.invoke("list"), [])

    def test_wrong_target_and_busy(self):
        self.invoke("seal", *self.key)
        for key in [(self.key[0], "task", "v2"), (self.key[0], "other", "v1"),
                    ("../other", "task", "v1")]:
            self.invoke("clean", *key, "cache", *self.flags, fails=True)
        (self.run_dir / ".busy").mkdir()
        self.invoke("clean", *self.key, "cache", *self.flags, fails=True)
        self.assertTrue(self.cache.exists())

    def test_external_directory(self):
        self.invoke("seal", *self.key)
        shared = self.root / "shared"
        shared.mkdir()
        marker = shared / "keep"
        marker.touch()
        self.cache.rmdir()
        self.cache.symlink_to(shared, target_is_directory=True)
        self.invoke("clean", *self.key, "cache", *self.flags, fails=True)
        self.assertTrue(marker.exists())

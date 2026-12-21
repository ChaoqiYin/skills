"""Exercise task cleanup through its CLI in isolated projects."""

import fcntl
import json
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from urllib.parse import quote


SKILLS = Path(__file__).resolve().parents[1] / "plugins/bottack/skills"
SCRIPT = SKILLS / "cleanup/scripts/resources.py"
HANDOFF = SKILLS / "bot-mode/scripts/handoff.py"
TASK = "base/tbl/rec1"


class CleanupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name).resolve()
        self.base = self.root / ".bottack"

    def invoke(self, *args, fails=False):
        result = subprocess.run([sys.executable, "-B", SCRIPT, "--project", self.root, *args],
                                capture_output=True, text=True, timeout=10)
        if fails:
            self.assertNotEqual(result.returncode, 0)
            return
        self.assertEqual(result.returncode, 0, result.stderr)
        return json.loads(result.stdout)

    def clean(self, task=TASK, *args):
        return self.invoke("clean", task, "--state", "done", "--apply", *args)

    def resource(self, task=TASK, version="v1"):
        record = self.invoke("init", task)
        self.assertEqual(record["taskKey"], quote(task, safe=""))
        run = Path(record["directory"])
        (run / "cache/build").write_bytes(b"build")
        (run / "evidence/video").write_bytes(b"video")
        if version:
            self.invoke("seal", run.name, task, version)
        return run

    def handoff(self, task):
        result = subprocess.run([
            sys.executable, "-B", HANDOFF, "init", "--project-root", self.root,
            "--task-id", task, "--run-id", "run1", "--issue-key", "check",
            "--phase", "verification", "--category", "verification",
            "--summary", "No data", "--attempt", "Start", "--attempt-result", "Failed",
            "--evidence", "log", "--condition", "Ready", "--next-step", "Retry",
        ], check=True, capture_output=True, text=True, timeout=10)
        return Path(json.loads(result.stdout)["path"])

    def artifacts(self, task=TASK):
        key = quote(task, safe="")
        audit = self.base / "audit" / (key + ".tsv")
        delivery = self.base / "deliveries" / key
        audit.parent.mkdir(parents=True, exist_ok=True)
        audit.write_text("ts\tphase\tdecision\twhy\tevidence\tresult\n")
        delivery.mkdir(parents=True)
        (delivery / "review.mp4").write_bytes(b"recording")
        return audit, delivery, self.handoff(task), self.resource(task)

    def paths(self, items):
        return {self.root / entry["path"] for entry in items}

    def test_list_and_preview_do_not_create_storage(self):
        self.assertEqual(self.invoke("list"), [])
        self.assertEqual(self.invoke("clean", TASK, "--state", "done")["preview"], [])
        self.assertFalse(self.base.exists())

    def test_done_removes_all_versions_and_only_the_exact_task(self):
        owned = {*self.artifacts(), self.resource(version="v2")}
        others = self.artifacts(TASK + "0")
        protected = [self.base / name for name in (
            "config.json", ".env", "config.json.previous.bak", "skills/verify/SKILL.md")]
        for path in protected:
            path.parent.mkdir(parents=True, exist_ok=True)
            path.write_bytes(b"{}")
        listed = self.invoke("list")
        self.assertEqual({item["kind"] for item in listed},
                         {"audit", "deliveries", "handoffs", "resources"})
        self.assertEqual(self.paths(item for item in listed if item["task"] == TASK), owned)
        preview = self.invoke("clean", TASK, "--state", "done")
        self.assertEqual(self.paths(preview["preview"]), owned)
        self.assertFalse(preview["removed"])
        self.assertTrue(all(path.exists() for path in owned))
        self.assertEqual(self.paths(self.clean()["removed"]), owned)
        self.assertFalse(any(path.exists() for path in owned))
        self.assertTrue(all(path.exists() for path in others))
        for path in protected:
            self.assertEqual(path.read_bytes(), b"{}")
        self.assertFalse(self.clean()["removed"])

    def test_only_explicit_terminal_states_allow_deletion(self):
        owned = self.artifacts()
        self.invoke("clean", TASK, "--apply", fails=True)
        for state in ("pending", "ready", "in_progress", "blocked", "in_review",
                      "awaiting_acceptance", "awaiting_merge", "unknown"):
            with self.subTest(state=state):
                self.invoke("clean", TASK, "--state", state, "--apply", fails=True)
        self.assertTrue(all(path.exists() for path in owned))

    def test_cancelled_retains_exclusions_and_active_runs(self):
        audit, delivery, handoff, run = self.artifacts()
        active = self.resource(version=None)
        args = ("clean", TASK, "--state", "cancelled", "--keep", delivery.relative_to(self.root))
        expected = {audit, handoff, run}
        self.assertEqual(self.paths(self.invoke(*args)["preview"]), expected)
        self.assertTrue(all(path.exists() for path in expected))
        self.assertEqual(self.paths(self.invoke(*args, "--apply")["removed"]), expected)
        self.assertFalse(self.invoke(*args, "--apply")["removed"])
        self.assertTrue(active.exists() and delivery.exists())

    def test_manual_cleanup_can_find_tasks_without_runs(self):
        task = "local task"
        handoff = self.handoff(task)
        log = self.base / "audit/local%20task.tsv"
        log.parent.mkdir()
        log.touch()
        self.assertEqual(self.paths(self.invoke("list")), {log, handoff})
        self.assertEqual(self.paths(self.clean(task)["removed"]), {log, handoff})
        self.assertFalse((self.base / "resources").exists())

    def test_history_with_only_a_record_is_still_discoverable(self):
        run = self.resource()
        for folder, name in (("cache", "build"), ("evidence", "video")):
            (run / folder / name).unlink()
            (run / folder).rmdir()
        record = run / "record.json"
        data = json.loads(record.read_bytes())
        data.pop("taskKey", None)
        data["removed"] = {"cache": {}, "evidence": {}}
        record.write_text(json.dumps(data))
        self.assertIn(run, self.paths(self.invoke("list")))
        self.clean()
        self.assertFalse(run.exists())

    def test_keep_protects_each_shared_item_and_its_container(self):
        audit, delivery, handoff, run = self.artifacts()
        extra = self.resource()
        result = self.clean(TASK, "--keep", (delivery / "review.mp4").relative_to(self.root),
                            "--keep", (run / "evidence/video").relative_to(self.root))
        self.assertEqual(self.paths(result["removed"]), {audit, handoff, extra})
        self.assertEqual((delivery / "review.mp4").read_bytes(), b"recording")
        self.assertEqual((run / "cache/build").read_bytes(), b"build")

    def test_busy_and_unsealed_runs_can_be_retried(self):
        busy = self.resource()
        active = self.resource(version=None)
        self.invoke("seal", "../other", TASK, "v1", fails=True)
        self.invoke("seal", busy.name, "other", "v1", fails=True)
        self.invoke("seal", busy.name, TASK, "v2", fails=True)
        (busy / ".busy").mkdir()
        self.assertEqual(self.paths(self.clean()["skipped"]), {active, busy})
        self.assertTrue(busy.exists() and active.exists())
        (busy / ".busy").rmdir()
        self.invoke("seal", active.name, TASK, "v1")
        self.assertEqual(self.paths(self.clean()["removed"]), {active, busy})

    def test_project_settings_protect_nested_artifacts(self):
        audit, delivery, _, run = self.artifacts()
        other = self.resource()
        env = delivery / ".env"
        skill = run / "cache/SKILL.md"
        custom = other / "evidence" / "handoffs"
        env.touch()
        skill.touch()
        custom.mkdir()
        config = dict(envFile=str(env.relative_to(self.root)),
                      verification={"skillPath": str(skill.relative_to(self.root))},
                      issueTracker={"handoffDirectory": str(custom.relative_to(self.root))})
        (self.base / "config.json").write_text(json.dumps(config))
        self.assertEqual(self.paths(self.clean()["skipped"]), {delivery, run, other})
        self.assertTrue(env.exists() and skill.exists() and custom.exists())
        self.assertFalse(audit.exists())

    def test_handoff_lock_and_linked_file_are_retried_independently(self):
        audit, delivery, handoff, run = self.artifacts()
        shared = self.root / "shared"
        os.link(audit, shared)
        with (handoff.parent / ".handoff.lock").open("a") as lock:
            fcntl.flock(lock, fcntl.LOCK_EX)
            result = self.clean()
            self.assertEqual(self.paths(result["skipped"]), {handoff, audit})
            self.assertEqual(self.paths(result["removed"]), {delivery, run})
            self.assertTrue(handoff.exists() and audit.exists() and shared.exists())
        shared.unlink()
        self.assertEqual(self.paths(self.clean()["removed"]), {handoff, audit})

    def test_bad_records_and_unknown_files_are_preserved(self):
        run = self.resource()
        (run / "record.json").write_text("{")
        handoff = self.handoff(TASK)
        invalid = handoff.with_name("blk_" + "0" * 24 + ".json")
        handoff.rename(invalid)
        unknown = self.base / "resources/unknown"
        unknown.mkdir()
        self.clean()
        self.assertTrue(all(path.exists() for path in (invalid, unknown, run)))

    def test_unsafe_paths_are_rejected(self):
        run = self.resource()
        for task in ("", ".", ".."):
            self.invoke("clean", task, "--state", "done", "--apply", fails=True)
        for path in ("../outside", self.root / "outside"):
            self.invoke("clean", TASK, "--state", "done", "--keep", path, "--apply", fails=True)
        self.assertTrue(run.exists())

    def test_symlinks_are_not_followed_or_removed(self):
        audit, delivery, _, run = self.artifacts()
        outside = self.root / "outside"
        outside.mkdir()
        marker = outside / "keep"
        marker.write_bytes(b"keep")
        audit.unlink()
        audit.symlink_to(marker)
        (delivery / "nested").symlink_to(outside, target_is_directory=True)
        cache = run / "cache"
        (cache / "build").unlink()
        cache.rmdir()
        cache.symlink_to(outside, target_is_directory=True)
        self.clean()
        self.assertEqual(marker.read_bytes(), b"keep")
        self.assertTrue(audit.is_symlink())
        self.assertTrue((delivery / "nested").is_symlink())
        self.assertTrue(cache.is_symlink())

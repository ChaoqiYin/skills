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

    def handoff(self, task, issue_key="check", base=None, table=None, record=None):
        command = [
            sys.executable, "-B", HANDOFF, "init", "--project-root", self.root,
            "--task-id", task, "--run-id", "run1", "--issue-key", issue_key,
            "--phase", "verification", "--category", "verification",
            "--summary", "No data", "--attempt", "Start", "--attempt-result", "Failed",
            "--evidence", "log", "--condition", "Ready", "--next-step", "Retry",
        ]
        for flag, value in (("--base-token", base), ("--table-id", table),
                            ("--record-id", record)):
            if value is not None:
                command.extend((flag, value))
        result = subprocess.run(command, check=True, capture_output=True, text=True, timeout=10)
        return Path(json.loads(result.stdout)["path"])

    def user_attachments(self, run, name="tok-file.bin", data=b"attachment"):
        cache = run / "cache/user-attachments"
        cache.mkdir(parents=True, exist_ok=True)
        (cache / name).write_bytes(data)
        return cache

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

    def test_later_linked_local_task_exposes_coordinates_and_cleans_by_local_id(self):
        task = "local task"
        handoff = self.handoff(task, base="base", table="tbl", record="rec1")
        audit, delivery, _, run = self.artifacts(task)
        listed = [item for item in self.invoke("list") if item.get("task") == task]
        self.assertEqual(self.paths(listed), {audit, delivery, handoff, run})
        expected = dict(baseToken="base", tableId="tbl", recordId="rec1")
        for item in listed:
            self.assertEqual(item["record"], expected)
            self.assertNotIn("recordHint", item)
        preview = self.invoke("clean", task, "--state", "done")
        self.assertEqual(self.paths(preview["preview"]), {audit, delivery, handoff, run})
        self.assertTrue(all(path.exists() for path in (audit, delivery, handoff, run)))
        removed = self.clean(task)
        self.assertEqual(self.paths(removed["removed"]), {audit, delivery, handoff, run})
        self.assertFalse(any(path.exists() for path in (audit, delivery, handoff, run)))

    def test_historical_run_records_list_standard_coordinates(self):
        task = "historical task"
        run = self.resource(task)
        record = run / "record.json"
        data = json.loads(record.read_bytes())
        data.update(baseToken="base", tableId="tbl", recordId="rec1")
        record.write_text(json.dumps(data))
        nested_task = "nested task"
        nested = self.resource(nested_task)
        nested_record = nested / "record.json"
        nested_data = json.loads(nested_record.read_bytes())
        nested_data["binding"] = dict(baseToken="base", tableId="tbl", recordId="rec2")
        nested_record.write_text(json.dumps(nested_data))
        listed = {item["task"]: item for item in self.invoke("list")}
        self.assertEqual(listed[task]["record"],
                         dict(baseToken="base", tableId="tbl", recordId="rec1"))
        self.assertEqual(listed[nested_task]["record"],
                         dict(baseToken="base", tableId="tbl", recordId="rec2"))
        self.assertNotIn("recordHint", listed[task])
        self.assertNotIn("recordHint", listed[nested_task])

    def test_incomplete_invalid_and_conflicting_coordinates_only_hint(self):
        missing_task = "missing task"
        missing_handoff = self.handoff(missing_task, base="base")
        missing_handoff_list = [
            item for item in self.invoke("list") if item.get("task") == missing_task]
        self.assertEqual(self.paths(missing_handoff_list), {missing_handoff})
        self.assertIn("Incomplete", missing_handoff_list[0]["recordHint"])
        self.assertNotIn("record", missing_handoff_list[0])

        invalid_task = "invalid task"
        invalid_handoff = self.handoff(
            invalid_task, base="bad base", table="tbl", record="rec1")
        invalid_handoff_list = [
            item for item in self.invoke("list") if item.get("task") == invalid_task]
        self.assertEqual(self.paths(invalid_handoff_list), {invalid_handoff})
        self.assertIn("Invalid", invalid_handoff_list[0]["recordHint"])
        self.assertNotIn("record", invalid_handoff_list[0])

        missing_record_task = "missing record task"
        missing_run = self.resource(missing_record_task)
        missing_record = missing_run / "record.json"
        missing_data = json.loads(missing_record.read_bytes())
        missing_data.update(tableId="tbl", recordId="rec1")
        missing_record.write_text(json.dumps(missing_data))
        missing_list = [
            item for item in self.invoke("list") if item.get("task") == missing_record_task]
        self.assertEqual(self.paths(missing_list), {missing_run})
        self.assertIn("Incomplete", missing_list[0]["recordHint"])
        self.assertNotIn("record", missing_list[0])
        removed = self.clean(missing_record_task)
        self.assertEqual(self.paths(removed["removed"]), {missing_run})

        invalid_record_task = "invalid record task"
        invalid_run = self.resource(invalid_record_task)
        invalid_record = invalid_run / "record.json"
        invalid_data = json.loads(invalid_record.read_bytes())
        invalid_data.update(baseToken="bad token", tableId="tbl", recordId="rec1")
        invalid_record.write_text(json.dumps(invalid_data))
        invalid_list = [
            item for item in self.invoke("list") if item.get("task") == invalid_record_task]
        self.assertEqual(self.paths(invalid_list), {invalid_run})
        self.assertIn("Invalid", invalid_list[0]["recordHint"])
        self.assertNotIn("record", invalid_list[0])

        conflict_record_task = "conflict record task"
        conflict_run = self.resource(conflict_record_task)
        conflict_record = conflict_run / "record.json"
        conflict_data = json.loads(conflict_record.read_bytes())
        conflict_data.update(baseToken="base", tableId="tbl", recordId="rec1")
        conflict_data["binding"] = dict(
            baseToken="base", tableId="tbl", recordId="rec2")
        conflict_record.write_text(json.dumps(conflict_data))
        conflict_list = [
            item for item in self.invoke("list") if item.get("task") == conflict_record_task]
        self.assertEqual(self.paths(conflict_list), {conflict_run})
        self.assertIn("Conflicting", conflict_list[0]["recordHint"])
        self.assertNotIn("record", conflict_list[0])

        conflict_task = "conflict handoff task"
        first = self.handoff(conflict_task, issue_key="one",
                             base="base", table="tbl", record="rec1")
        second = self.handoff(conflict_task, issue_key="two",
                              base="base", table="tbl", record="rec2")
        handoff_conflict_list = [
            item for item in self.invoke("list") if item.get("task") == conflict_task]
        self.assertEqual(self.paths(handoff_conflict_list), {first, second})
        for item in handoff_conflict_list:
            self.assertIn("Conflicting", item["recordHint"])
            self.assertNotIn("record", item)

        canonical_task = "base/tbl/rec1"
        canonical = self.handoff(
            canonical_task, base="base", table="tbl", record="rec2")
        canonical_list = [
            item for item in self.invoke("list") if item.get("task") == canonical_task]
        self.assertEqual(self.paths(canonical_list), {canonical})
        self.assertIn("Conflicting", canonical_list[0]["recordHint"])
        self.assertNotIn("record", canonical_list[0])

    def test_canonical_task_run_lists_canonical_coordinates_without_declarations(self):
        run = self.resource()
        listed = [item for item in self.invoke("list") if item.get("kind") == "resources"]
        self.assertEqual(self.paths(listed), {run})
        self.assertEqual(listed[0]["task"], TASK)
        self.assertEqual(listed[0]["record"],
                         dict(baseToken="base", tableId="tbl", recordId="rec1"))
        self.assertNotIn("recordHint", listed[0])
        handed = self.handoff(TASK)
        listed = [item for item in self.invoke("list") if item.get("task") == TASK]
        self.assertEqual(self.paths(listed), {run, handed})
        for item in listed:
            self.assertEqual(item["record"],
                             dict(baseToken="base", tableId="tbl", recordId="rec1"))
            self.assertNotIn("recordHint", item)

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

    def test_clean_user_attachments_preview_and_apply_scope(self):
        run = self.resource()
        other_run = self.resource()
        other_task = self.resource(task=TASK + "0")
        cache = self.user_attachments(run)
        partial = cache / (".partial-" + "a" * 32)
        partial.write_bytes(b"partial")
        other_cache = self.user_attachments(other_run)
        other_task_cache = self.user_attachments(other_task)
        before = sorted((path.relative_to(cache).as_posix(), path.read_bytes())
                        for path in cache.rglob("*") if path.is_file())
        preview = self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name)
        self.assertEqual(self.paths(preview["preview"]), {cache})
        item = preview["preview"][0]
        self.assertEqual(item["task"], TASK)
        self.assertEqual(item["run"], run.name)
        self.assertEqual(item["bytes"], len(b"attachment") + len(b"partial"))
        self.assertFalse(preview["removed"] or preview["skipped"])
        self.assertEqual(sorted((path.relative_to(cache).as_posix(), path.read_bytes())
                                for path in cache.rglob("*") if path.is_file()), before)
        self.assertFalse((self.base / ".cleanup.lock").exists())
        applied = self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name, "--apply")
        self.assertEqual(self.paths(applied["removed"]), {cache})
        self.assertFalse(cache.exists())
        self.assertTrue((run / "cache/build").is_file())
        self.assertTrue((run / "evidence/video").is_file())
        self.assertTrue((run / "record.json").is_file())
        self.assertTrue(other_cache.is_dir() and other_task_cache.is_dir())
        self.assertFalse((self.base / ".cleanup.lock").exists())
        again = self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name, "--apply")
        self.assertFalse(again["removed"] or again["preview"] or again["skipped"])

    def test_list_user_attachments_finds_unsealed_and_interrupted_leftovers(self):
        self.assertEqual(self.invoke("list-user-attachments"), [])
        self.assertFalse(self.base.exists())
        run = self.resource(version=None)
        other = self.resource()
        cache = self.user_attachments(run)
        (cache / (".partial-" + "b" * 32)).write_bytes(b"partial")
        listed = self.invoke("list-user-attachments")
        self.assertEqual(len(listed), 1)
        item = listed[0]
        self.assertEqual(item["kind"], "userAttachments")
        self.assertEqual(item["task"], TASK)
        self.assertEqual(item["taskKey"], quote(TASK, safe=""))
        self.assertEqual(item["run"], run.name)
        self.assertEqual(self.root / item["path"], cache)
        self.assertEqual(item["bytes"], len(b"attachment") + len(b"partial"))
        self.assertIsNone(item["version"])
        self.assertFalse(item["busy"])
        self.assertNotIn("error", item)
        self.assertFalse((self.base / ".cleanup.lock").exists())
        self.assertEqual(self.paths(self.invoke("list")), {other, run})
        preview = self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name)
        self.assertEqual(self.paths(preview["preview"]), {cache})

    def test_clean_user_attachments_verifies_ownership_and_ids(self):
        run = self.resource(version=None)
        cache = self.user_attachments(run)
        preview = self.invoke("clean-user-attachments", "--task", TASK + "0", "--run", run.name)
        self.assertFalse(preview["preview"])
        self.assertEqual(self.paths(preview["skipped"]), {cache})
        self.assertIn("another task", preview["skipped"][0]["error"])
        applied = self.invoke("clean-user-attachments", "--task", TASK + "0",
                              "--run", run.name, "--apply")
        self.assertFalse(applied["removed"])
        self.assertEqual(self.paths(applied["skipped"]), {cache})
        self.assertTrue(cache.is_dir())
        for bad_run in ("../other", run.name.upper(), "0" * 31):
            self.invoke("clean-user-attachments", "--task", TASK, "--run", bad_run, fails=True)
        for bad_task in ("", ".", ".."):
            self.invoke("clean-user-attachments", "--task", bad_task, "--run", run.name, fails=True)
        missing = self.invoke("clean-user-attachments", "--task", TASK, "--run", "0" * 32)
        self.assertFalse(missing["preview"] or missing["skipped"])
        self.assertTrue(cache.is_dir())

    def test_clean_user_attachments_respects_cleanup_and_busy_locks(self):
        run = self.resource(version=None)
        cache = self.user_attachments(run)
        lock = self.base / ".cleanup.lock"
        lock.mkdir()
        preview = self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name)
        self.assertFalse(preview["preview"])
        self.assertEqual(self.paths(preview["skipped"]), {cache})
        self.assertIn("busy", preview["skipped"][0]["error"])
        self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name,
                    "--apply", fails=True)
        self.assertTrue(cache.is_dir() and lock.is_dir())
        lock.rmdir()
        busy = run / ".busy"
        busy.mkdir()
        preview = self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name)
        self.assertFalse(preview["preview"])
        self.assertEqual(self.paths(preview["skipped"]), {cache})
        self.assertIn("busy", preview["skipped"][0]["error"])
        applied = self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name, "--apply")
        self.assertFalse(applied["removed"])
        self.assertEqual(self.paths(applied["skipped"]), {cache})
        self.assertIn("busy", applied["skipped"][0]["error"])
        self.assertTrue(cache.is_dir() and busy.is_dir())
        self.assertFalse(lock.exists())
        busy.rmdir()
        applied = self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name, "--apply")
        self.assertEqual(self.paths(applied["removed"]), {cache})
        self.assertFalse(cache.exists())

    def test_clean_user_attachments_preserves_symlinks_and_hardlinks(self):
        run = self.resource()
        outside = self.root / "outside"
        outside.mkdir()
        marker = outside / "keep"
        marker.write_bytes(b"keep")
        cache = run / "cache/user-attachments"
        cache.mkdir()
        (cache / "linked").symlink_to(marker)
        preview = self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name)
        self.assertFalse(preview["preview"])
        self.assertEqual(self.paths(preview["skipped"]), {cache})
        applied = self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name, "--apply")
        self.assertFalse(applied["removed"])
        self.assertEqual(self.paths(applied["skipped"]), {cache})
        self.assertTrue(cache.is_dir() and (cache / "linked").is_symlink())
        self.assertEqual(marker.read_bytes(), b"keep")
        (cache / "linked").unlink()
        (cache / "real").write_bytes(b"data")
        link = self.root / "hard"
        os.link(cache / "real", link)
        applied = self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name, "--apply")
        self.assertFalse(applied["removed"])
        self.assertTrue(cache.is_dir())
        link.unlink()
        applied = self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name, "--apply")
        self.assertEqual(self.paths(applied["removed"]), {cache})
        self.assertFalse(cache.exists())

    def test_clean_user_attachments_rejects_symlinked_cache_paths(self):
        run = self.resource(version=None)
        outside = self.root / "outside"
        outside.mkdir()
        keep = outside / "keep"
        keep.write_bytes(b"keep")
        target = run / "cache/user-attachments"
        target.symlink_to(outside, target_is_directory=True)
        listed = self.invoke("list-user-attachments")
        self.assertEqual(self.paths(item for item in listed if item["run"] == run.name), {target})
        self.assertIn("error", next(item for item in listed if item["run"] == run.name))
        preview = self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name)
        self.assertFalse(preview["preview"])
        self.assertEqual(self.paths(preview["skipped"]), {target})
        applied = self.invoke("clean-user-attachments", "--task", TASK, "--run", run.name, "--apply")
        self.assertFalse(applied["removed"])
        self.assertTrue(target.is_symlink())
        self.assertEqual(sorted(outside.iterdir()), [keep])
        self.assertEqual(keep.read_bytes(), b"keep")
        other = self.resource(version=None)
        cache = other / "cache"
        (cache / "build").unlink()
        cache.rmdir()
        cache.symlink_to(outside, target_is_directory=True)
        preview = self.invoke("clean-user-attachments", "--task", TASK, "--run", other.name)
        self.assertFalse(preview["preview"])
        self.assertEqual(self.paths(preview["skipped"]), {other / "cache/user-attachments"})
        applied = self.invoke("clean-user-attachments", "--task", TASK, "--run", other.name, "--apply")
        self.assertFalse(applied["removed"])
        self.assertTrue(cache.is_symlink())
        self.assertEqual(sorted(outside.iterdir()), [keep])

    def test_terminal_clean_still_removes_run_with_user_attachments(self):
        run = self.resource()
        cache = self.user_attachments(run)
        listed = self.invoke("list")
        self.assertEqual({item["kind"] for item in listed}, {"resources"})
        preview = self.invoke("clean", TASK, "--state", "done")
        self.assertEqual(self.paths(preview["preview"]), {run})
        removed = self.clean()
        self.assertEqual(self.paths(removed["removed"]), {run})
        self.assertFalse(run.exists() or cache.exists())

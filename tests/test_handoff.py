"""Exercise persistent blocker handoffs through their local command interface."""

import copy
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "plugins/bottack/skills/lark-issue-tracker/scripts/handoff.py"
)


class HandoffTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="bottack-handoff-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name) / "project with spaces"
        self.root.mkdir()

    def invoke(self, action, *arguments, input_text=None):
        return subprocess.run(
            [sys.executable, str(SCRIPT), action, *arguments],
            input=input_text, capture_output=True, text=True, timeout=10,
        )

    def successful(self, result):
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, "")
        return json.loads(result.stdout)

    def rejected(self, result):
        self.assertEqual(result.returncode, 2, result.stdout)
        self.assertEqual(result.stdout, "")
        self.assertFalse(json.loads(result.stderr)["ok"])

    def init_arguments(self, *extra):
        return [
            "--project-root", str(self.root),
            "--task-id", "base-1/table-1/record-1", "--run-id", "run-1",
            "--issue-key", "verify-startup", "--phase", "verification",
            "--category", "verification", "--summary", "The verification server cannot start.",
            "--evidence", "evidence/startup.log", "--attempt", "Start the verification server.",
            "--attempt-result", "The required dependency was not installed.",
            "--condition", "The server starts and its health check passes.",
            "--next-step", "Install the declared dependency and rerun the health check.",
            *extra,
        ]

    def create(self, *extra):
        result = self.successful(self.invoke("init", *self.init_arguments(*extra)))
        return Path(result["path"]), result["handoff"]

    def write(self, document):
        return self.invoke(
            "write", "--project-root", str(self.root), "--input", "-",
            input_text=json.dumps(document),
        )

    def listing(self, *extra):
        return self.successful(self.invoke("list", "--project-root", str(self.root), *extra))["handoffs"]

    def configure_directory(self, value):
        path = self.root / ".bottack/models.json"
        path.parent.mkdir(exist_ok=True)
        path.write_text(json.dumps({"issueTracker": {"handoffDirectory": value}}))

    def test_initialization_has_stable_identity_and_never_overwrites_an_existing_handoff(self):
        path, document = self.create()
        before = path.read_bytes()
        timestamp = path.stat().st_mtime_ns
        again = self.successful(self.invoke("init", *self.init_arguments(
            "--run-id", "run-2", "--phase", "recovery", "--category", "dependency",
            "--summary", "An updated description.",
        )))
        self.assertFalse(again["created"])
        self.assertEqual(again["handoff"], document)
        self.assertEqual(path.read_bytes(), before)
        self.assertEqual(path.stat().st_mtime_ns, timestamp)
        self.assertEqual(path.name, document["blockerKey"] + ".json")
        distinct = self.successful(self.invoke("init", *self.init_arguments("--issue-key", "tool-launch")))
        self.assertNotEqual(distinct["handoff"]["blockerKey"], document["blockerKey"])

    def test_unknown_stage_preserves_handoff_without_assuming_implementation(self):
        path, doc = self.create("--record-id", "record-1")
        self.assertEqual(doc["resumeState"], "unknown")
        self.assertEqual(doc["remoteOperations"]["mention"]["status"], "pending")
        doc["resumeConditions"][0].update(status="met", evidence=["health.log"])
        doc["status"] = "resolved"
        self.rejected(self.write(doc))
        doc["resumeState"] = "in_review"
        doc["evidence"].append("review.json")
        self.successful(self.write(doc))
        self.assertEqual(json.loads(path.read_text())["resumeState"], "in_review")

    def test_stage_change_needs_evidence(self):
        _, doc = self.create("--record-id", "record-1", "--resume-state", "awaiting_acceptance")
        doc["resumeState"] = "in_progress"
        self.rejected(self.write(doc))
        doc["evidence"].append("history.json")
        self.successful(self.write(doc))

    def test_read_only_commands_do_not_create_directories(self):
        self.assertEqual(self.listing(), [])
        self.rejected(self.invoke("read", "--project-root", str(self.root), "--blocker-key", "blk_" + "0" * 24))
        self.rejected(self.invoke("validate", "--file", str(self.root / "missing.json")))
        self.assertEqual(list(self.root.iterdir()), [])

    def test_read_and_validate_preserve_the_document(self):
        path, document = self.create()
        before = path.read_bytes()
        actual = self.successful(self.invoke(
            "read", "--project-root", str(self.root), "--blocker-key", document["blockerKey"],
        ))
        self.assertEqual(actual, document)
        result = self.successful(self.invoke("validate", "--file", str(path)))
        self.assertTrue(result["valid"])
        self.assertEqual(path.read_bytes(), before)

    def test_unicode_and_shell_punctuation_are_preserved_as_data(self):
        summary = '\u9a8c\u8bc1\u65e0\u6cd5\u542f\u52a8 $(touch unexpected-file); "quoted"'
        path, document = self.create("--summary", summary)
        self.assertEqual(document["summary"], summary)
        self.assertEqual(json.loads(path.read_text())["summary"], summary)
        self.assertFalse((self.root / "unexpected-file").exists())

    def test_updates_append_run_evidence_and_reject_stale_revisions(self):
        path, document = self.create()
        stale = copy.deepcopy(document)
        document["runId"] = "run-2"
        document["phase"] = "recovery"
        document["evidence"].append("evidence/retry.log")
        document["attempts"].append({
            "runId": "run-2", "action": "Check the installation.",
            "result": "The package is still missing.", "evidence": ["evidence/retry.log"],
        })
        result = self.successful(self.write(document))
        self.assertTrue(result["changed"])
        self.assertEqual(result["revision"], 2)
        actual = json.loads(path.read_text())
        self.assertEqual(actual["attempts"][0], stale["attempts"][0])
        self.assertEqual(actual["attempts"][1]["runId"], "run-2")
        before = path.read_bytes()
        self.rejected(self.write(stale))
        self.assertEqual(path.read_bytes(), before)
        unchanged = self.successful(self.write(actual))
        self.assertFalse(unchanged["changed"])
        self.assertEqual(path.read_bytes(), before)

    def test_previous_evidence_conditions_and_record_identity_cannot_be_erased(self):
        path, document = self.create("--base-token", "base-1", "--table-id", "table-1", "--record-id", "record-1")
        before = path.read_bytes()
        cases = []
        for field in ("evidence", "attempts", "resumeConditions"):
            modified = copy.deepcopy(document)
            modified[field] = []
            cases.append(modified)
        modified = copy.deepcopy(document)
        modified["resumeConditions"][0]["description"] = "A weaker condition."
        cases.append(modified)
        modified = copy.deepcopy(document)
        modified["task"]["recordId"] = "another-record"
        cases.append(modified)
        for modified in cases:
            with self.subTest(modified=modified):
                self.rejected(self.write(modified))
                self.assertEqual(path.read_bytes(), before)

    def test_resolution_requires_proof_and_keeps_unfinished_remote_operations_visible(self):
        path, document = self.create("--resume-state", "in_review", "--record-url", "https://example.invalid/base/test?record=record-1")
        document["status"] = "resolved"
        self.rejected(self.write(document))
        document["resumeConditions"][0]["status"] = "met"
        self.rejected(self.write(document))
        document["resumeConditions"][0]["evidence"] = ["evidence/health-passed.log"]
        self.successful(self.write(document))
        items = self.listing()
        self.assertEqual(len(items), 1)
        self.assertEqual(items[0]["status"], "resolved")
        self.assertIn("blockRecord", items[0]["pendingOperations"])
        document = json.loads(path.read_text())
        for name in ("blockRecord", "comment", "mention", "resumeRecord"):
            document["remoteOperations"][name] = {
                "status": "succeeded", "id": "remote-" + name,
                "error": None, "evidence": ["evidence/" + name + ".json"],
            }
        self.successful(self.write(document))
        self.assertEqual(self.listing(), [])
        self.assertEqual(len(self.listing("--all")), 1)

    def test_unknown_comment_must_be_reconciled_before_retry(self):
        path, document = self.create("--record-id", "record-1")
        document["remoteOperations"]["comment"] = {
            "status": "unknown", "id": None, "error": "The response timed out.",
            "evidence": ["evidence/comment-timeout.log"],
        }
        self.successful(self.write(document))
        document = json.loads(path.read_text())
        before = path.read_bytes()
        document["remoteOperations"]["comment"]["status"] = "pending"
        self.rejected(self.write(document))
        self.assertEqual(path.read_bytes(), before)
        document["remoteOperations"]["comment"]["status"] = "failed"
        self.rejected(self.write(document))
        document["remoteOperations"]["comment"]["evidence"].append("evidence/complete-comment-search.json")
        self.successful(self.write(document))
        document = json.loads(path.read_text())
        document["remoteOperations"]["comment"]["status"] = "pending"
        document["remoteOperations"]["comment"]["error"] = None
        self.successful(self.write(document))

    def test_successful_comment_requires_identifier_and_cannot_be_reset(self):
        path, document = self.create("--record-id", "record-1")
        operation = document["remoteOperations"]["comment"]
        operation.update(status="succeeded", evidence=["evidence/comment.json"])
        self.rejected(self.write(document))
        operation["id"] = "comment-1"
        self.successful(self.write(document))
        document = json.loads(path.read_text())
        before = path.read_bytes()
        document["remoteOperations"]["comment"]["status"] = "pending"
        self.rejected(self.write(document))
        self.assertEqual(path.read_bytes(), before)

    def test_later_record_sync_failure_preserves_the_original_success(self):
        path, document = self.create("--record-id", "record-1")
        operation = document["remoteOperations"]["blockRecord"]
        operation.update(status="succeeded", id="record-1", evidence=["evidence/blocked.json"])
        self.successful(self.write(document))
        document = json.loads(path.read_text())
        operation = document["remoteOperations"]["blockRecord"]
        operation.update(status="unknown", error="A later detail update timed out.")
        operation["evidence"].append("evidence/detail-sync-timeout.log")
        self.successful(self.write(document))
        actual = json.loads(path.read_text())
        self.assertEqual(actual["remoteOperations"]["blockRecord"]["status"], "unknown")
        previous = [item for item in actual["remoteHistory"] if item["operation"] == "blockRecord"]
        self.assertTrue(any(item["status"] == "succeeded" and item["id"] == "record-1" for item in previous))
        before = path.read_bytes()
        actual["remoteHistory"] = []
        self.rejected(self.write(actual))
        self.assertEqual(path.read_bytes(), before)

    def test_resolving_a_linked_task_atomically_preserves_resume_work_without_authorization(self):
        path, document = self.create("--record-id", "record-1", "--resume-state", "awaiting_acceptance")
        for name in ("blockRecord", "comment", "mention"):
            document["remoteOperations"][name].update(
                status="succeeded", id=name + "-1", evidence=["evidence/" + name + ".json"],
            )
        document["resumeConditions"][0].update(status="met", evidence=["evidence/recovered.log"])
        document["status"] = "resolved"
        self.successful(self.write(document))
        actual = json.loads(path.read_text())
        self.assertEqual(actual["resumeState"], "awaiting_acceptance")
        self.assertEqual(actual["remoteOperations"]["resumeRecord"]["status"], "pending")
        self.assertEqual(self.listing()[0]["pendingOperations"], ["resumeRecord"])
        actual["remoteOperations"]["resumeRecord"].update(
            status="not_authorized", error="Record update authorization is not available.",
        )
        self.successful(self.write(actual))
        self.assertEqual(self.listing()[0]["pendingOperations"], ["resumeRecord"])

    def test_resume_condition_evidence_is_append_only(self):
        path, document = self.create()
        document["resumeConditions"][0].update(status="met", evidence=["evidence/health-passed.log"])
        self.successful(self.write(document))
        actual = json.loads(path.read_text())
        before = path.read_bytes()
        actual["resumeConditions"][0]["evidence"] = ["evidence/different.log"]
        self.rejected(self.write(actual))
        self.assertEqual(path.read_bytes(), before)
        actual["resumeConditions"][0]["evidence"] = ["evidence/health-passed.log", "evidence/different.log"]
        self.successful(self.write(actual))

    def test_business_decisions_and_technical_failures_share_one_format(self):
        _, technical = self.create()
        self.assertIsNone(technical["decision"])
        for category in ("tool", "dependency", "verification", "permission", "remote_write", "other", "business_decision"):
            with self.subTest(category=category):
                _, document = self.create("--issue-key", category.replace("_", "-"), "--category", category)
                self.assertEqual(document["category"], category)
                self.assertEqual(document["decision"] is None, category != "business_decision")

    def test_malformed_duplicate_unknown_fields_and_tampered_keys_are_rejected_without_writes(self):
        path, document = self.create()
        before = path.read_bytes()
        invalid = ['{"version":', '{"version":1,"version":1}', 'NaN']
        for change in (
            {"version": True}, {"unexpected": 1}, {"blockerKey": "blk_" + "0" * 24},
            {"updatedAt": "20261209T12:00:00+00:00"},
        ):
            invalid.append(json.dumps({**document, **change}))
        for text in invalid:
            with self.subTest(text=text):
                self.rejected(self.invoke(
                    "write", "--project-root", str(self.root), "--input", "-", input_text=text,
                ))
                self.assertEqual(path.read_bytes(), before)

    def test_configured_directory_is_used_and_project_escape_is_rejected(self):
        self.configure_directory("state/handoffs")
        path, _ = self.create()
        self.assertEqual(path.parent, (self.root / "state/handoffs").resolve())
        outside = Path(self.temporary.name) / "outside"
        outside.mkdir()
        (self.root / "external").symlink_to(outside, target_is_directory=True)
        for directory in (str(outside), "../outside", "external/handoffs", "."):
            with self.subTest(directory=directory):
                self.configure_directory(directory)
                self.rejected(self.invoke("init", *self.init_arguments("--issue-key", "escape")))
        self.assertEqual(list(outside.iterdir()), [])

    def test_symbolic_handoff_cannot_redirect_writes(self):
        path, document = self.create()
        outside = Path(self.temporary.name) / "untouched.json"
        outside.write_text(path.read_text())
        before = outside.read_bytes()
        path.unlink()
        path.symlink_to(outside)
        self.rejected(self.write(document))
        self.assertEqual(outside.read_bytes(), before)

    def test_corrupt_project_configuration_can_be_reported_with_an_explicit_local_directory(self):
        configuration = self.root / ".bottack/models.json"
        configuration.parent.mkdir()
        configuration.write_text('{"broken":')
        before = configuration.read_bytes()
        self.rejected(self.invoke("init", *self.init_arguments()))
        result = self.successful(self.invoke("init", *self.init_arguments(
            "--handoff-directory", ".bottack/handoffs", "--issue-key", "project-configuration",
            "--phase", "setup", "--category", "other",
        )))
        self.assertTrue(Path(result["path"]).is_file())
        self.assertEqual(configuration.read_bytes(), before)
        items = self.successful(self.invoke(
            "list", "--project-root", str(self.root), "--handoff-directory", ".bottack/handoffs",
        ))["handoffs"]
        self.assertEqual(len(items), 1)
        self.rejected(self.invoke("init", *self.init_arguments("--handoff-directory", "../outside")))

    def test_concurrent_updates_cannot_overwrite_each_other(self):
        path, document = self.create()
        processes = []
        for index in range(2):
            incoming = copy.deepcopy(document)
            incoming["evidence"].append(f"evidence/run-{index}.log")
            input_file = self.root / f"pending-{index}.json"
            input_file.write_text(json.dumps(incoming))
            process = subprocess.Popen(
                [sys.executable, str(SCRIPT), "write", "--project-root", str(self.root), "--input", str(input_file)],
                stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
            )
            processes.append(process)
        try:
            results = [process.communicate(timeout=10) for process in processes]
            self.assertEqual(sorted(process.returncode for process in processes), [0, 2], results)
        finally:
            for process in processes:
                if process.poll() is None:
                    process.kill()
                    process.wait()
        actual = json.loads(path.read_text())
        self.assertEqual(actual["revision"], 2)
        self.assertEqual(len(actual["evidence"]), 2)
        self.assertEqual(actual["evidence"][0], document["evidence"][0])
        self.assertIn(actual["evidence"][1], ["evidence/run-0.log", "evidence/run-1.log"])


if __name__ == "__main__":
    unittest.main()

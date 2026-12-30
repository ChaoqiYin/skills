import importlib.util
import json
from pathlib import Path
import unittest


TRACKER = Path(__file__).resolve().parents[1] / "plugins/bottack/skills/lark-issue-tracker"
SPEC = importlib.util.spec_from_file_location("delivery", TRACKER / "scripts/delivery.py")
delivery = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(delivery)


class DeliveryTests(unittest.TestCase):
    def setUp(self):
        text = (TRACKER / "references/delivery-check.md").read_text()
        self.data = json.loads(text.split("```json")[1].split("```")[0])

    def confirm(self, kind, **extra):
        self.data["confirmed"].append(dict(record=self.data["record"], version=self.data["version"],
                                           kind=kind, id="remote-id", **extra))

    def test_missing_review_and_failed_verification(self):
        for key, value in (("implementers", []), ("reviews", []), ("reviews", [None]),
                           ("verification", 42), ("verification", dict(self.data["verification"], status="ISSUES")),
                           ("reconciled", False)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                delivery.plan(dict(self.data, **{key: value}))

    def test_distinct_sessions_and_matching_version(self):
        for field, value in (("session", "implementation-session"), ("session", "review-session"),
                             ("version", "old"), ("evidence", "")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                delivery.plan(dict(self.data, verification=dict(self.data["verification"], **{field: value})))

    def test_invalid_session_ids_block_merge(self):
        self.prepare_merge()
        for invalid in ("", " ", " padded ", 1, None, []):
            for key in ("implementers", "reviews", "verification"):
                with self.subTest(key=key, value=invalid), self.assertRaises(ValueError):
                    if key == "implementers":
                        value = [invalid]
                    elif key == "reviews":
                        value = [dict(self.data[key][0], session=invalid)]
                    else:
                        value = dict(self.data[key], session=invalid)
                    delivery.plan(dict(self.data, **{key: value}))
        for key in ("implementers", "reviews"):
            with self.assertRaises(ValueError):
                delivery.plan(dict(self.data, **{key: self.data[key] * 2}))

    def test_same_column_and_partial_upload(self):
        self.data["confirmed"] = []
        self.assertEqual(delivery.plan(self.data), dict(action="upload", field="fldExample",
                                                       files=self.data["files"]))
        self.confirm("attachment", file=self.data["recording"])
        self.assertEqual(delivery.plan(self.data)["files"], [self.data["diagram"]])
        self.data["attachmentFieldIds"] = []
        with self.assertRaises(ValueError):
            delivery.plan(self.data)

    def test_report_retries_and_version_change(self):
        self.confirm("attachment", file=self.data["diagram"])
        self.assertEqual(delivery.plan(self.data)["kind"], "acceptance")
        self.confirm("acceptance")
        self.assertEqual(delivery.plan(self.data)["state"], "awaiting_acceptance")
        self.data["version"] = "second"
        for check in [*self.data["reviews"], self.data["verification"]]:
            check["version"] = "second"
        self.assertEqual(delivery.plan(self.data)["files"], self.data["files"])
        for name in self.data["files"]:
            self.confirm("attachment", file=name)
        self.assertEqual(delivery.plan(self.data)["kind"], "acceptance")

    def test_completion_requires_current_acceptance(self):
        self.confirm("attachment", file=self.data["diagram"])
        self.confirm("acceptance")
        self.data.update(state="awaiting_acceptance", acceptedVersion="old")
        with self.assertRaises(ValueError):
            delivery.plan(self.data)
        self.data["pullRequest"] = None
        self.assertEqual(delivery.plan(self.data)["action"], "wait")
        self.data["acceptedVersion"] = self.data["version"]
        self.assertEqual(delivery.plan(self.data)["kind"], "completion")
        self.confirm("completion")
        self.assertEqual(delivery.plan(self.data)["state"], "done")

    def prepare_merge(self):
        self.confirm("attachment", file=self.data["diagram"])
        self.confirm("acceptance")
        version = self.data["version"]
        url = "https://example.org/org/project/pull/4"
        self.data.update(state="awaiting_merge", acceptedVersion=version,
                         pullRequest=dict(url=url, target="main", head=version, status="open", ready=True),
                         manualMergeApproval=dict(record=self.data["record"], version=version,
                                                  url=url, target="main", actor="person-1"))

    def test_merge_only_after_manual_transition_and_complete_after_confirmation(self):
        self.prepare_merge()
        request = self.data["pullRequest"]
        self.assertEqual(delivery.plan(dict(self.data, state="awaiting_acceptance")), {"action": "wait"})
        self.assertEqual(delivery.plan(self.data), dict(action="merge", url=request["url"],
                                                       target="main", head=self.data["version"]))
        request.update(status="merged", mergeCommit="result")
        del request["ready"]
        self.assertEqual(delivery.plan(self.data)["kind"], "completion")
        self.confirm("completion")
        self.assertEqual(delivery.plan(self.data), dict(action="transition", state="done"))

    def test_merge_rejects_missing_or_mismatched_approval(self):
        self.prepare_merge()
        for key, value in (("manualMergeApproval", None), ("pullRequest", None), ("confirmed", []),
                           ("acceptedVersion", "old"), ("reconciled", False)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                delivery.plan(dict(self.data, **{key: value}))
        for key in ("record", "version", "url", "target", "actor"):
            approval = dict(self.data["manualMergeApproval"], **{key: " " if key == "actor" else "other"})
            with self.subTest(key=key), self.assertRaises(ValueError):
                delivery.plan(dict(self.data, manualMergeApproval=approval))

    def test_merge_rejects_unverified_remote_even_with_completion_report(self):
        self.prepare_merge()
        self.confirm("completion")
        for update in (dict(head="other"), dict(ready=1), dict(ready=False), dict(status="closed"),
                       dict(status="unknown"), dict(mergeCommit="result"), dict(status="merged"),
                       dict(status="merged", mergeCommit=" ")):
            with self.subTest(update=update), self.assertRaises(ValueError):
                delivery.plan(dict(self.data, pullRequest=dict(self.data["pullRequest"], **update)))

    def test_document_without_runtime(self):
        self.data.update(files=[], recording=None, diagram=None, fields={}, confirmed=[])
        with self.assertRaises(ValueError):
            delivery.plan(self.data)
        self.data.update(recordingRequired=False, diagramRequired=False)
        self.assertEqual(delivery.plan(self.data)["kind"], "acceptance")

    def test_git_branch_merge_without_pull_request_url(self):
        self.confirm("attachment", file=self.data["diagram"])
        self.confirm("acceptance")
        version = self.data["version"]
        branch = "feat/no-pr"
        self.data.update(
            state="awaiting_merge",
            acceptedVersion=version,
            pullRequest=dict(branch=branch, target="main", head=version, status="open", ready=True),
            manualMergeApproval=dict(record=self.data["record"], version=version,
                                     branch=branch, target="main", actor="person-1"),
        )
        self.assertEqual(delivery.plan(self.data),
                         dict(action="merge", target="main", head=version, branch=branch))
        for bad_branch in ("other", " ", None):
            with self.subTest(branch=bad_branch), self.assertRaises(ValueError):
                delivery.plan(dict(self.data, pullRequest=dict(self.data["pullRequest"], branch=bad_branch)))
        self.data["pullRequest"].update(status="merged", mergeCommit="result")
        del self.data["pullRequest"]["ready"]
        self.assertEqual(delivery.plan(self.data)["kind"], "completion")
        self.confirm("completion")
        self.assertEqual(delivery.plan(self.data), dict(action="transition", state="done"))

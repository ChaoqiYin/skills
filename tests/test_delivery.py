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
        for key, value in (("implementers", []), ("reviews", []), ("verification", dict(self.data["verification"], status="ISSUES")),
                           ("reconciled", False)):
            with self.subTest(key=key), self.assertRaises(ValueError):
                delivery.plan(dict(self.data, **{key: value}))

    def test_distinct_sessions_and_matching_version(self):
        for field, value in (("session", "implementation-session"), ("session", "review-session"),
                             ("version", "old"), ("evidence", "")):
            with self.subTest(field=field), self.assertRaises(ValueError):
                delivery.plan(dict(self.data, verification=dict(self.data["verification"], **{field: value})))

    def test_same_column_and_partial_upload(self):
        self.data["confirmed"] = []
        for key in ["attachments", "recordings"]:
            self.data["fields"] = {key: "fldExample"}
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
        self.assertEqual(delivery.plan(self.data)["action"], "wait")
        self.data["acceptedVersion"] = self.data["version"]
        self.assertEqual(delivery.plan(self.data)["kind"], "completion")
        self.confirm("completion")
        self.assertEqual(delivery.plan(self.data)["state"], "done")

    def test_document_without_runtime(self):
        self.data.update(files=[], recording=None, diagram=None, fields={}, confirmed=[])
        with self.assertRaises(ValueError):
            delivery.plan(self.data)
        self.data.update(recordingRequired=False, diagramRequired=False)
        self.assertEqual(delivery.plan(self.data)["kind"], "acceptance")

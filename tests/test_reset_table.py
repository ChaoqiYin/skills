import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch

PLUGIN = Path(__file__).resolve().parents[1] / "plugins/bottack"
SCRIPT = PLUGIN / "skills/lark-issue-tracker/scripts/reset_table.py"
SPEC = importlib.util.spec_from_file_location("reset_table", SCRIPT)
reset = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(reset)


class TableResetTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "models.json"
        config = json.loads((PLUGIN / "models.json").read_text())
        config["repository"]["authorization"]["commit"] = True
        tracker = config["issueTracker"]
        tracker.update(provider="lark-base", url="https://example.org", baseToken="base",
                       tableId="tblDemo", viewId="vewDemo")
        tracker["authorization"]["scope"] = "Assigned only"
        tracker["fields"]["status"] = "fldStatus"
        self.original = json.dumps(config)
        self.path.write_text(self.original)
        self.fields = {"fldPrimary": dict(name="Original", type="text", is_primary=True),
                       "fldStatus": dict(name="Legacy", type="select", options=[]),
                       "fldExtra": dict(name="Other", type="text")}
        self.writes = []
        for item in (patch.object(reset, "call", side_effect=self.remote),
                     patch("builtins.print"), patch.object(reset.time, "sleep")):
            item.start()
            self.addCleanup(item.stop)

    def remote(self, tracker, command, *args):
        if command == "+view-get":
            return {"view_id": "vewDemo"}
        if command == "+field-list":
            return {"fields": [dict(field_id=k, **v) for k, v in self.fields.items()]}
        if command == "+field-get":
            return {"field": dict(field_id=args[1], **self.fields[args[1]])}
        self.writes.append(command)
        if command == "+field-delete":
            self.assertIn("--yes", args)
            self.assertNotEqual(args[1], "fldPrimary")
            if args[1] not in self.fields:
                raise subprocess.CalledProcessError(1, command)
            del self.fields[args[1]]
            if args[1] == "fldOld":
                self.fields.pop("fldReverse", None)
            return
        payload = json.loads(args[args.index("--json") + 1])
        if command == "+field-update":
            self.assertIn("--yes", args)
            self.fields[args[1]] = dict(payload, is_primary=True)
        elif command == "+field-create":
            for item in payload:
                self.fields[f"fld{len(self.fields)}"] = item
        else:
            self.fail(command)

    def test_preview(self):
        reset.reset(self.path, False)
        self.assertFalse(self.writes)
        self.assertEqual(self.path.read_text(), self.original)

    def test_reset_and_repeat(self):
        reset.reset(self.path, True)
        saved = self.path.read_bytes()
        self.assertEqual(json.loads(saved)["repository"], json.loads(self.original)["repository"])
        t = json.loads(saved)["issueTracker"]
        self.assertEqual(len(set(t["fields"].values())), 9)
        self.assertNotIn("fldStatus", self.fields)
        self.assertEqual(t["fields"]["title"], "fldPrimary")
        self.assertEqual(self.fields[t["fields"]["acceptance"]]["type"], "text")
        self.assertCountEqual([f["name"] for f in self.fields.values()], reset.UI["fields"].values())
        self.assertNotIn("progress", t["fields"])
        self.assertEqual(self.fields[t["fields"]["recordings"]]["type"], "attachment")
        self.assertEqual(set(t["fields"]), set(reset.UI["fields"]))
        self.assertEqual(set(t["fields"]), set(json.loads(self.original)["issueTracker"]["fields"]))
        self.assertFalse(self.fields[t["fields"]["dependencies"]]["bidirectional"])
        self.assertNotIn("fldExtra", self.fields)
        self.assertEqual(len(t["states"]), 8)
        self.assertEqual(t["authorization"]["scope"], "Assigned only")
        for key in ("execute", "updateRecords", "comment", "mention"):
            self.assertIs(t["authorization"][key], True)
        reset.reset(self.path, True)
        self.assertEqual(self.path.read_bytes(), saved)
        self.assertEqual(self.writes, ["+field-delete", "+field-delete", "+field-update", "+field-create"])

    def test_legacy_progress_field_is_removed(self):
        config = json.loads(self.original)
        config["issueTracker"]["fields"]["progress"] = "fldLegacy"
        self.path.write_text(json.dumps(config))
        legacy = dict(name="Legacy progress", type="text")
        self.fields["fldLegacy"] = legacy.copy()
        reset.reset(self.path, True)
        self.assertNotIn("fldLegacy", self.fields)
        self.assertNotIn("progress", json.loads(self.path.read_bytes())["issueTracker"]["fields"])

    def test_existing_recording_column_is_reused(self):
        self.fields["fldVideo"] = dict(name=reset.UI["fields"]["recordings"], type="attachment")
        reset.reset(self.path, True)
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["recordings"], "fldVideo")
        self.assertEqual(self.writes.count("+field-update"), 1)

    def test_partial_failure(self):
        def fail(tracker, command, *args):
            if command == "+field-create":
                raise subprocess.CalledProcessError(1, command)
            return self.remote(tracker, command, *args)
        reset.call.side_effect = fail
        with self.assertRaises(subprocess.CalledProcessError):
            reset.reset(self.path, True)
        self.assertEqual(self.path.read_text(), self.original)

    def test_missing_readback(self):
        reset.call.side_effect = lambda t, c, *a: None if c == "+field-create" else self.remote(t, c, *a)
        with self.assertRaisesRegex(ValueError, "verification failed"):
            reset.reset(self.path, True)
        self.assertEqual(self.path.read_text(), self.original)

    def test_old_mapping_is_ignored(self):
        self.fields["fldOther"] = reset.schema("tblDemo")["status"]
        reset.reset(self.path, True)
        fields = json.loads(self.path.read_text())["issueTracker"]["fields"]
        self.assertEqual(fields["status"], "fldOther")
        self.assertNotIn("fldStatus", self.fields)

    def test_ambiguous_primary_is_rejected_before_deletion(self):
        self.fields["fldExtra"]["is_primary"] = True
        with self.assertRaisesRegex(ValueError, "primary"):
            reset.reset(self.path, True)
        self.assertFalse(self.writes)

    def test_replace_bidirectional_dependencies(self):
        self.fields["fldOld"] = dict(reset.schema("tblDemo")["dependencies"], bidirectional=True)
        self.fields["fldReverse"] = dict(name="Reverse", type="link", bidirectional=True)
        reset.reset(self.path, True)
        self.assertNotIn("fldReverse", self.fields)
        self.assertNotIn("fldOld", self.fields)
        self.assertEqual(len(self.fields), 9)

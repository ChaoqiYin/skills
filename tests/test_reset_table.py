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
        self.path = Path(folder.name) / "config.json"
        config = json.loads((PLUGIN / "config.json").read_text())
        config["roles"]["review"] = "claude"
        tracker = config["issueTracker"]
        tracker.update(provider="lark-base", url="https://example.org", baseToken="base",
                       tableId="tblDemo", viewId="vewDemo")
        tracker["fields"]["status"] = "fldStatus"
        self.original = json.dumps(config)
        self.path.write_text(self.original)
        self.fields = {"fldPrimary": dict(name="Original", type="text", is_primary=True),
                       "fldStatus": dict(name="Other status", type="select", options=[]),
                       "fldExtra": dict(name="Other", type="text")}
        self.table = {"id": "tblDemo"}
        self.writes = []
        for item in (patch.object(reset, "call", side_effect=self.remote),
                     patch("builtins.print"), patch.object(reset.time, "sleep")):
            item.start()
            self.addCleanup(item.stop)

    def apply(self):
        reset.reset(self.path, reset.reset(self.path))

    def test_invalid_configuration_stops_before_remote_access(self):
        config = json.loads(self.original)
        config["issueTracker"]["authorization"] = {"execute": True}
        self.path.write_text(json.dumps(config))
        with self.assertRaises(ValueError):
            reset.reset(self.path)
        reset.call.assert_not_called()

    def test_preview_is_bound_to_fields_and_target(self):
        digest = reset.reset(self.path)
        self.fields["fldNew"] = dict(name="New", type="text")
        with self.assertRaisesRegex(ValueError, "Preview mismatch"):
            reset.reset(self.path, digest)
        del self.fields["fldNew"]
        self.fields["fldExtra"]["type"] = "number"
        with self.assertRaisesRegex(ValueError, "Preview mismatch"):
            reset.reset(self.path, digest)
        self.fields["fldExtra"]["type"] = "text"
        self.path.write_text(self.original.replace("tblDemo", "tblOther"))
        with self.assertRaisesRegex(ValueError, "Preview mismatch"):
            reset.reset(self.path, digest)
        self.assertFalse(self.writes)

    def test_reset_only_changes_mappings(self):
        self.apply()
        before = json.loads(self.original)
        after = json.loads(self.path.read_bytes())
        for key in ("fields", "states"):
            del before["issueTracker"][key], after["issueTracker"][key]
        self.assertEqual(after, before)

    def remote(self, tracker, command, *args):
        if command == "+table-get":
            return {"table": self.table}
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
            self.fields[args[1]] = dict(payload, is_primary=args[1] == "fldPrimary")
        elif command == "+field-create":
            for item in payload:
                self.fields[f"fld{len(self.fields)}"] = item
        else:
            self.fail(command)

    def cli_remote(self, tracker, command, *args):
        if command == "+view-get":
            return {"view": {"id": "vewDemo"}}
        if command == "+field-list":
            fields = [dict(v, id=k) for k, v in self.fields.items()]
            fields.append(fields.pop(0))
            for field in fields:
                field.pop("is_primary", None)
            return {"fields": fields, "total": len(fields)}
        return self.remote(tracker, command, *args)

    def test_cli_reset_and_reciprocal_delete_readback(self):
        reset.call.side_effect = self.cli_remote
        self.table["primary_field"] = "fldPrimary"
        self.fields["fldOld"] = dict(name="Old", type="link")
        self.fields["fldReverse"] = dict(name="Reverse", type="link")
        reset.reset(self.path)
        self.assertFalse(self.writes)
        self.apply()
        saved = json.loads(self.path.read_text())["issueTracker"]["fields"]
        self.assertEqual(saved["title"], "fldPrimary")
        self.assertEqual(set(saved), set(reset.UI["fields"]))
        self.writes.clear()
        self.apply()
        self.assertFalse(self.writes)

    def test_invalid_table_metadata_stops_before_writes(self):
        reset.call.side_effect = self.cli_remote
        for table, primary in (("tblOther", "fldPrimary"), ("tblDemo", "fldUnknown")):
            self.table = dict(id=table, primary_field=primary)
            with self.subTest(table=table), self.assertRaises(ValueError):
                self.apply()
            self.assertFalse(self.writes)
            self.assertEqual(self.path.read_text(), self.original)

    def test_conflicting_ids_and_incomplete_lists_stop_before_writes(self):
        view = {"view": {"id": "vewDemo"}}
        for responses in (
            [{"view": {"id": "vewOther", "view_id": "vewDemo"}}],
            [view, {"fields": [{"id": "fldOther", "field_id": "fldPrimary"}]}],
            [view, {"fields": [{"id": "fldPrimary"}], "total": 2}],
        ):
            reset.call.side_effect = responses
            with self.subTest(responses=responses), self.assertRaises(ValueError):
                self.apply()
            self.assertEqual(self.path.read_text(), self.original)

    def test_preview(self):
        reset.reset(self.path)
        self.assertFalse(self.writes)
        self.assertEqual(self.path.read_text(), self.original)

    def test_reset_and_repeat(self):
        self.apply()
        saved = self.path.read_bytes()
        self.assertEqual(json.loads(saved)["roles"], json.loads(self.original)["roles"])
        t = json.loads(saved)["issueTracker"]
        self.assertEqual(len(set(t["fields"].values())), 10)
        self.assertNotIn("fldStatus", self.fields)
        self.assertEqual(t["fields"]["title"], "fldPrimary")
        self.assertEqual(self.fields[t["fields"]["acceptance"]]["type"], "text")
        task_type = self.fields[t["fields"]["taskType"]]
        self.assertEqual(task_type["type"], "select")
        self.assertIs(task_type["multiple"], False)
        self.assertEqual([item["name"] for item in task_type["options"]], reset.UI["taskTypes"])
        self.assertEqual(len(task_type["options"]), 2)
        self.assertCountEqual([f["name"] for f in self.fields.values()], reset.UI["fields"].values())
        self.assertNotIn("progress", t["fields"])
        self.assertEqual(self.fields[t["fields"]["attachments"]]["type"], "attachment")
        self.assertEqual(set(t["fields"]), set(reset.UI["fields"]))
        self.assertEqual(set(t["fields"]), set(json.loads(self.original)["issueTracker"]["fields"]))
        self.assertFalse(self.fields[t["fields"]["dependencies"]]["bidirectional"])
        self.assertNotIn("fldExtra", self.fields)
        self.assertEqual(len(t["states"]), 9)
        self.assertTrue(t["states"]["awaiting_merge"])
        self.assertNotIn("authorization", t)
        self.assertNotIn("repository", json.loads(saved))
        self.apply()
        self.assertEqual(self.path.read_bytes(), saved)
        self.assertEqual(self.writes, ["+field-delete", "+field-delete", "+field-update", "+field-create"])

    def test_task_type_options_in_reverse_order_preserve_field(self):
        field = reset.schema("tblDemo")["taskType"]
        field["options"].reverse()
        self.fields["fldType"] = field
        self.apply()
        self.assertEqual(json.loads(self.path.read_bytes())["issueTracker"]["fields"]["taskType"], "fldType")
        self.assertEqual(self.fields["fldType"], field)

    def test_task_type_conflict_stops_before_deletion(self):
        self.fields["fldType"] = dict(name=reset.UI["fields"]["taskType"], type="text")
        with self.assertRaisesRegex(ValueError, "Conflicting task type"):
            self.apply()
        self.assertFalse(self.writes)

    def test_existing_attachment_column_is_reused(self):
        self.fields["fldVideo"] = dict(name=reset.UI["fields"]["attachments"], type="attachment")
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["attachments"], "fldVideo")
        self.assertEqual(self.writes.count("+field-update"), 1)

    def test_attachment_conflict_stops_before_deletion(self):
        self.fields["fldVideo"] = dict(name=reset.UI["fields"]["attachments"], type="attachment")
        self.fields["fldFiles"] = dict(name=reset.UI["fields"]["attachments"], type="attachment")
        with self.assertRaisesRegex(ValueError, "Conflicting attachment"):
            self.apply()
        self.assertFalse(self.writes)

    def test_partial_failure(self):
        def fail(tracker, command, *args):
            if command == "+field-create":
                raise subprocess.CalledProcessError(1, command)
            return self.remote(tracker, command, *args)
        reset.call.side_effect = fail
        with self.assertRaises(subprocess.CalledProcessError):
            self.apply()
        self.assertEqual(self.path.read_text(), self.original)

    def test_missing_readback(self):
        reset.call.side_effect = lambda t, c, *a: None if c == "+field-create" else self.remote(t, c, *a)
        with self.assertRaisesRegex(ValueError, "verification failed"):
            self.apply()
        self.assertEqual(self.path.read_text(), self.original)

    def test_actual_fields_override_stale_mapping(self):
        self.fields["fldOther"] = reset.schema("tblDemo")["status"]
        self.apply()
        fields = json.loads(self.path.read_text())["issueTracker"]["fields"]
        self.assertEqual(fields["status"], "fldOther")
        self.assertNotIn("fldStatus", self.fields)

    def test_ambiguous_primary_is_rejected_before_deletion(self):
        self.fields["fldExtra"]["is_primary"] = True
        with self.assertRaisesRegex(ValueError, "primary"):
            self.apply()
        self.assertFalse(self.writes)

    def test_replace_bidirectional_dependencies(self):
        self.fields["fldOld"] = dict(reset.schema("tblDemo")["dependencies"], bidirectional=True)
        self.fields["fldReverse"] = dict(name="Reverse", type="link", bidirectional=True)
        self.apply()
        self.assertNotIn("fldReverse", self.fields)
        self.assertNotIn("fldOld", self.fields)
        self.assertEqual(len(self.fields), 10)

    def test_missing_primary_marker_never_assumes_the_first_field(self):
        del self.fields["fldPrimary"]["is_primary"]
        with self.assertRaisesRegex(ValueError, "primary"):
            self.apply()
        self.assertFalse(self.writes)
        self.assertEqual(self.path.read_text(), self.original)

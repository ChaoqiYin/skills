import copy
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
        self.view_get = {"view": {"view_id": "vewDemo"}}
        self.views = [{"view_id": "vewDemo", "view_type": "grid"}]
        self.view_hierarchies = {"vewDemo": None}
        self.hierarchy_error = {}
        self.view_list_calls = []
        self.hierarchy_calls = []
        self.writes = []
        self.deleted = []
        for item in (patch.object(reset, "call", side_effect=self.remote),
                     patch("builtins.print"), patch.object(reset.time, "sleep")):
            item.start()
            self.addCleanup(item.stop)

    def apply(self):
        reset.reset(self.path, reset.reset(self.path))

    def update_config(self, **changes):
        config = json.loads(self.path.read_text())
        config["issueTracker"]["fields"].update(changes)
        self.original = json.dumps(config)
        self.path.write_text(self.original)

    def option(self, args, name, default):
        if name in args:
            return args[args.index(name) + 1]
        return default

    def remote(self, tracker, command, *args):
        if command == "+table-get":
            return {"table": self.table}
        if command == "+view-get":
            return self.view_get
        if command == "+view-get-hierarchy":
            view_id = self.option(args, "--view-id", tracker["viewId"])
            self.hierarchy_calls.append(view_id)
            if view_id in self.hierarchy_error:
                raise self.hierarchy_error[view_id]
            view = {"view_id": view_id, "view_type": "grid"}
            field_id = self.view_hierarchies.get(view_id)
            if field_id:
                view["property"] = {"hierarchy_config": {"field_id": field_id}}
            return {"view": view}
        if command == "+view-list":
            offset = int(self.option(args, "--offset", 0))
            limit = int(self.option(args, "--limit", 100))
            self.view_list_calls.append((offset, limit))
            items = copy.deepcopy(self.views[offset:offset + limit])
            return {"views": items, "total": len(self.views)}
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
            self.deleted.append(args[1])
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

    def test_cli_reset_and_reciprocal_delete_readback(self):
        reset.call.side_effect = self.cli_remote
        self.table["primary_field"] = "fldPrimary"
        self.fields["fldOld"] = dict(name="Old", type="link", link_table="tblOther")
        self.fields["fldReverse"] = dict(name="Reverse", type="link", link_table="tblOther")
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
        hierarchy = {"view": {"view_id": "vewDemo", "view_type": "grid"}}
        for responses in (
            [{"view": {"id": "vewOther", "view_id": "vewDemo"}}],
            [view, {"view": {"view_id": "vewOther"}}, {"fields": []}],
            [view, hierarchy, {"fields": [{"id": "fldOther", "field_id": "fldPrimary"}]}],
            [view, hierarchy, {"fields": [{"id": "fldPrimary"}], "total": 2}],
        ):
            reset.call.side_effect = responses
            with self.subTest(responses=responses), self.assertRaises(ValueError):
                self.apply()
            self.assertEqual(self.path.read_text(), self.original)
        self.assertFalse(self.writes)

    def test_preview(self):
        reset.reset(self.path)
        self.assertFalse(self.writes)
        self.assertEqual(self.path.read_text(), self.original)

    def test_reset_and_repeat(self):
        self.apply()
        saved = self.path.read_bytes()
        self.assertEqual(json.loads(saved)["roles"], json.loads(self.original)["roles"])
        t = json.loads(saved)["issueTracker"]
        self.assertEqual(len(set(t["fields"].values())), 12)
        self.assertNotIn("fldStatus", self.fields)
        self.assertEqual(t["fields"]["title"], "fldPrimary")
        self.assertEqual(self.fields[t["fields"]["acceptance"]]["type"], "text")
        task_type = self.fields[t["fields"]["taskType"]]
        self.assertEqual(task_type["type"], "select")
        self.assertIs(task_type["multiple"], False)
        self.assertEqual([item["name"] for item in task_type["options"]], reset.UI["taskTypes"])
        self.assertEqual(len(task_type["options"]), 3)
        self.assertCountEqual([f["name"] for f in self.fields.values()], reset.UI["fields"].values())
        self.assertNotIn("progress", t["fields"])
        self.assertIn("parentRecord", t["fields"])
        self.assertEqual(self.fields[t["fields"]["parentRecord"]]["type"], "link")
        self.assertEqual(self.fields[t["fields"]["parentRecord"]]["link_table"], "tblDemo")
        self.assertIs(self.fields[t["fields"]["parentRecord"]]["bidirectional"], False)
        self.assertIs(self.fields[t["fields"]["parentRecord"]]["multiple"], False)
        self.assertNotIn("is_primary", self.fields[t["fields"]["parentRecord"]])
        self.assertNotEqual(t["fields"]["parentRecord"], t["fields"]["dependencies"])
        self.assertEqual(self.fields[t["fields"]["attachments"]]["type"], "attachment")
        self.assertEqual(self.fields[t["fields"]["userAttachments"]]["type"], "attachment")
        self.assertNotEqual(t["fields"]["attachments"], t["fields"]["userAttachments"])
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

    def test_user_attachment_column_is_created_after_details(self):
        created = []
        original = self.remote

        def capture(tracker, command, *args):
            if command == "+field-create":
                created.extend(json.loads(args[args.index("--json") + 1]))
            return original(tracker, command, *args)

        reset.call.side_effect = capture
        self.apply()
        names = [field["name"] for field in created]
        labels = reset.UI["fields"]
        self.assertEqual(names.index(labels["userAttachments"]),
                         names.index(labels["details"]) + 1)

    def test_existing_user_attachment_column_is_reused(self):
        self.fields["fldUser"] = dict(name=reset.UI["fields"]["userAttachments"], type="attachment")
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["userAttachments"], "fldUser")
        self.assertNotEqual(fields["userAttachments"], fields["attachments"])
        self.assertEqual(len(fields), 12)

    def test_explicit_user_attachment_mapping_preserves_old_column(self):
        self.fields["fldShots"] = dict(name="截图", type="attachment")
        self.update_config(userAttachments="fldShots")
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["userAttachments"], "fldShots")
        self.assertEqual(self.fields["fldShots"]["name"], "截图")
        self.assertEqual(self.fields["fldShots"]["type"], "attachment")
        self.assertNotIn("+field-delete-fldShots", self.writes)
        names = [field["name"] for field in self.fields.values()]
        self.assertEqual(names.count("用户附件"), 0)
        self.assertEqual(len(fields), 12)

    def test_mapped_user_attachment_name_duplicating_template_target_stops_before_writes(self):
        self.fields["fldUser"] = dict(name=reset.UI["fields"]["attachments"], type="attachment")
        self.fields["fldDelivery"] = dict(name="旧交付附件", type="attachment")
        self.update_config(attachments="fldDelivery", userAttachments="fldUser")
        with self.assertRaisesRegex(ValueError, "Conflicting user attachment"):
            self.apply()
        self.assertFalse(self.writes)
        self.assertEqual(self.path.read_text(), self.original)

    def test_user_attachment_conflicts_stop_before_deletion(self):
        self.fields["fldUser"] = dict(name=reset.UI["fields"]["userAttachments"], type="attachment")
        self.fields["fldOther"] = dict(name=reset.UI["fields"]["userAttachments"], type="attachment")
        with self.assertRaisesRegex(ValueError, "Conflicting user attachment"):
            self.apply()
        self.assertFalse(self.writes)
        del self.fields["fldOther"]
        self.fields["fldUser"]["type"] = "text"
        with self.assertRaisesRegex(ValueError, "Conflicting user attachment"):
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

    def test_bidirectional_same_table_relation_blocks_dependency_reuse(self):
        self.fields["fldOld"] = dict(reset.schema("tblDemo")["dependencies"], bidirectional=True)
        self.fields["fldReverse"] = dict(name="Reverse", type="link", bidirectional=True)
        before = copy.deepcopy(self.fields)
        with self.assertRaisesRegex(ValueError, "Conflicting dependency"):
            self.apply()
        self.assertFalse(self.writes)
        self.assertEqual(self.fields, before)

    def test_missing_primary_marker_never_assumes_the_first_field(self):
        del self.fields["fldPrimary"]["is_primary"]
        with self.assertRaisesRegex(ValueError, "primary"):
            self.apply()
        self.assertFalse(self.writes)
        self.assertEqual(self.path.read_text(), self.original)

    def test_legacy_two_option_task_type_is_preserved_and_extended(self):
        options = [{"name": "需求", "id": "optReq", "color": 3},
                   {"name": "缺陷", "id": "optBug", "color": 1}]
        self.fields["fldLegacyType"] = dict(
            name=reset.UI["fields"]["taskType"], type="select", multiple=False,
            options=options)
        self.update_config(taskType="fldLegacyType")
        digest = reset.reset(self.path)
        self.assertFalse(self.writes)
        self.assertEqual(self.fields["fldLegacyType"]["options"], options)
        reset.reset(self.path, digest)
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["taskType"], "fldLegacyType")
        updated = self.fields["fldLegacyType"]
        self.assertEqual(updated["options"][:2], options)
        self.assertEqual([item["name"] for item in updated["options"]],
                         ["需求", "缺陷", "任务"])
        self.assertEqual(len(fields), 12)

    def test_mapped_custom_named_task_type_is_preserved_by_id(self):
        options = [{"name": "需求", "id": "optReq", "color": 3},
                   {"name": "缺陷", "id": "optBug", "color": 1}]
        self.fields["fldCustomType"] = dict(
            name="类别", type="select", multiple=False, options=options)
        self.update_config(taskType="fldCustomType")
        digest = reset.reset(self.path)
        self.assertFalse(self.writes)
        reset.reset(self.path, digest)
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["taskType"], "fldCustomType")
        updated = self.fields["fldCustomType"]
        self.assertEqual(updated["name"], "类别")
        self.assertEqual(updated["options"][:2], options)
        self.assertEqual([item["name"] for item in updated["options"]],
                         ["需求", "缺陷", "任务"])
        self.assertIn("fldCustomType", self.fields)
        self.assertEqual(len(fields), 12)

    def test_mapped_custom_named_task_type_with_standard_name_candidate_stops(self):
        self.fields["fldCustomType"] = dict(
            name="类别", type="select", multiple=False,
            options=[{"name": "需求"}, {"name": "缺陷"}])
        self.fields["fldStandardType"] = dict(
            name=reset.UI["fields"]["taskType"], type="select", multiple=False,
            options=[{"name": "需求"}, {"name": "缺陷"}])
        self.update_config(taskType="fldCustomType")
        with self.assertRaisesRegex(ValueError, "Conflicting task type column name"):
            self.apply()
        self.assertFalse(self.writes)
        self.assertIn("fldCustomType", self.fields)
        self.assertEqual(self.path.read_text(), self.original)

    def test_task_type_with_unknown_option_stops_before_deletion(self):
        self.fields["fldLegacyType"] = dict(
            name=reset.UI["fields"]["taskType"], type="select", multiple=False,
            options=[{"name": "缺陷"}, {"name": "自定义"}])
        with self.assertRaisesRegex(ValueError, "Conflicting task type"):
            self.apply()
        self.assertFalse(self.writes)
        self.assertEqual(self.path.read_text(), self.original)

    def test_configured_mapping_names_and_hierarchy_conflicts(self):
        schema = reset.schema("tblDemo")
        cases = [
            (
                lambda: (
                    self.fields.update(fldDeps=dict(
                        schema["dependencies"], name=reset.UI["fields"]["status"])),
                    self.update_config(dependencies="fldDeps"),
                ),
                "Conflicting dependency",
            ),
            (
                lambda: (
                    self.fields.update(fldHierarchy=dict(
                        schema["dependencies"], name="上级")),
                    self.view_hierarchies.update(vewDemo="fldHierarchy"),
                    self.update_config(dependencies="fldHierarchy"),
                ),
                "Hierarchy field conflicts",
            ),
            (
                lambda: (
                    self.fields.update(fldHierarchy=dict(
                        schema["dependencies"], name="上级", bidirectional=True)),
                    self.view_hierarchies.update(vewDemo="fldHierarchy"),
                ),
                "Conflicting hierarchy field",
            ),
        ]
        for index, (arrange, message) in enumerate(cases):
            with self.subTest(index=index):
                self.setUp()
                arrange()
                with self.assertRaisesRegex(ValueError, message):
                    self.apply()
                self.assertFalse(self.writes)
                self.assertEqual(self.path.read_text(), self.original)

    def test_task_type_append_readback_preserves_original_option_metadata_and_order(self):
        mutations = (
            ("id", lambda options: options[0].update(id="optChanged")),
            ("hue", lambda options: options[0].update(hue="Red")),
            ("order", lambda options: options.reverse()),
        )
        for label, mutate in mutations:
            with self.subTest(label=label):
                self.setUp()
                options = [
                    {"name": "需求", "id": "optNeed", "hue": "Blue", "lightness": "Lighter"},
                    {"name": "缺陷", "id": "optBug", "hue": "Orange", "lightness": "Lighter"},
                ]
                self.fields["fldLegacyType"] = dict(
                    name=reset.UI["fields"]["taskType"], type="select", multiple=False,
                    options=options)
                self.update_config(taskType="fldLegacyType")
                digest = reset.reset(self.path)
                original_remote = self.remote

                def tamper(tracker, command, *args):
                    result = original_remote(tracker, command, *args)
                    if command == "+field-update" \
                            and args[args.index("--field-id") + 1] == "fldLegacyType":
                        mutate(self.fields["fldLegacyType"]["options"])
                    return result

                reset.call.side_effect = tamper
                with self.assertRaisesRegex(ValueError, "verification failed"):
                    reset.reset(self.path, digest)
                self.assertEqual(self.path.read_text(), self.original)

    def test_reset_creates_standard_parent_column_single_same_table(self):
        created = []
        original = self.remote

        def capture(tracker, command, *args):
            if command == "+field-create":
                created.extend(json.loads(args[args.index("--json") + 1]))
            return original(tracker, command, *args)

        reset.call.side_effect = capture
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(set(fields), set(reset.UI["fields"]))
        self.assertEqual(len(fields), 12)
        parent = self.fields[fields["parentRecord"]]
        self.assertEqual(parent, dict(
            name=reset.UI["fields"]["parentRecord"], type="link", link_table="tblDemo",
            bidirectional=False, multiple=False))
        self.assertNotIn("is_primary", parent)
        self.assertNotEqual(fields["parentRecord"], fields["dependencies"])
        self.assertEqual(
            [field["name"] for field in created].count(
                reset.UI["fields"]["parentRecord"]), 1)

    def test_unique_existing_parent_column_is_reused_without_rename_or_delete(self):
        original_parent = dict(
            name=reset.UI["fields"]["parentRecord"], type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.fields["fldParent"] = copy.deepcopy(original_parent)
        created = []
        original = self.remote

        def capture(tracker, command, *args):
            if command == "+field-create":
                created.extend(json.loads(args[args.index("--json") + 1]))
            return original(tracker, command, *args)

        reset.call.side_effect = capture
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["parentRecord"], "fldParent")
        self.assertEqual(self.fields["fldParent"], original_parent)
        self.assertNotIn("fldParent", self.deleted)
        self.assertNotIn(reset.UI["fields"]["parentRecord"],
                         [field["name"] for field in created])
        self.assertEqual(len(fields), 12)

    def test_selected_view_hierarchy_is_reused_as_parent_record_and_never_dependency(self):
        original_parent = dict(
            name="Parent task", type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.fields["fldHierarchy"] = copy.deepcopy(original_parent)
        self.view_hierarchies["vewDemo"] = "fldHierarchy"
        created = []
        original = self.remote

        def capture(tracker, command, *args):
            if command == "+field-create":
                created.extend(json.loads(args[args.index("--json") + 1]))
            return original(tracker, command, *args)

        reset.call.side_effect = capture
        preview = reset.reset(self.path)
        self.assertIsNotNone(preview)
        self.assertFalse(self.writes)
        reset.reset(self.path, preview)
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["parentRecord"], "fldHierarchy")
        self.assertEqual(self.fields["fldHierarchy"], original_parent)
        self.assertNotIn("fldHierarchy", self.deleted)
        self.assertNotIn(reset.UI["fields"]["parentRecord"],
                         [field["name"] for field in created])
        self.assertEqual(len(fields), 12)

        self.setUp()
        self.fields["fldHierarchy"] = dict(
            name=reset.UI["fields"]["dependencies"], type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.view_hierarchies["vewDemo"] = "fldHierarchy"
        with self.assertRaisesRegex(ValueError, "Conflicting dependency"):
            self.apply()
        self.assertFalse(self.writes)
        self.assertIn("fldHierarchy", self.fields)

    def test_explicit_parent_record_mapping_preserves_custom_column(self):
        original_parent = dict(
            name="Parent task", type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.fields["fldParent"] = copy.deepcopy(original_parent)
        self.update_config(parentRecord="fldParent")
        created = []
        original = self.remote

        def capture(tracker, command, *args):
            if command == "+field-create":
                created.extend(json.loads(args[args.index("--json") + 1]))
            return original(tracker, command, *args)

        reset.call.side_effect = capture
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["parentRecord"], "fldParent")
        self.assertEqual(self.fields["fldParent"], original_parent)
        self.assertNotIn("fldParent", self.deleted)
        self.assertNotIn(reset.UI["fields"]["parentRecord"],
                         [field["name"] for field in created])
        self.assertEqual(len(fields), 12)

    def test_configured_parent_record_can_be_protected_hierarchy_field(self):
        original_parent = dict(
            name="Parent task", type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.fields["fldHierarchy"] = copy.deepcopy(original_parent)
        self.view_hierarchies["vewDemo"] = "fldHierarchy"
        self.update_config(parentRecord="fldHierarchy")
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["parentRecord"], "fldHierarchy")
        self.assertEqual(self.fields["fldHierarchy"], original_parent)
        self.assertNotIn("fldHierarchy", self.deleted)
        self.assertEqual(len(fields), 12)

    def test_parent_record_conflicts_stop_before_writes(self):
        parent_label = reset.UI["fields"]["parentRecord"]
        valid = dict(name="Supervisor", type="link", link_table="tblDemo",
                     bidirectional=False, multiple=False)

        def configure_missing():
            self.update_config(parentRecord="fldMissing")

        def configure_title():
            self.update_config(parentRecord="fldPrimary")

        def configure_text():
            self.fields["fldParent"] = dict(name="Supervisor", type="text")
            self.update_config(parentRecord="fldParent")

        def configure_multiple():
            self.fields["fldParent"] = dict(valid, multiple=True)
            self.update_config(parentRecord="fldParent")

        def configure_bidirectional():
            self.fields["fldParent"] = dict(valid, bidirectional=True)
            self.update_config(parentRecord="fldParent")

        def configure_other_table():
            self.fields["fldParent"] = dict(valid, link_table="tblOther")
            self.update_config(parentRecord="fldParent")

        def configure_conflicting_metadata():
            self.fields["fldParent"] = dict(valid, link_table_id="tblOther")
            self.update_config(parentRecord="fldParent")

        def configure_shared_dependency():
            self.fields["fldParent"] = dict(valid)
            self.update_config(dependencies="fldParent", parentRecord="fldParent")

        def two_named_parents():
            self.fields["fldParentA"] = dict(valid, name=parent_label)
            self.fields["fldParentB"] = dict(valid, name=parent_label)

        def named_parent_invalid():
            self.fields["fldParent"] = dict(name=parent_label, type="text")

        def named_parent_multiple():
            self.fields["fldParent"] = dict(valid, name=parent_label, multiple=True)

        def named_parent_other_table():
            self.fields["fldParent"] = dict(
                valid, name=parent_label, link_table="tblOther")

        def named_parent_and_renamed_hierarchy():
            self.fields["fldParent"] = dict(valid, name=parent_label)
            self.fields["fldHierarchy"] = dict(valid, name="Parent task")
            self.view_hierarchies["vewDemo"] = "fldHierarchy"

        def configured_parent_and_renamed_hierarchy():
            self.fields["fldParent"] = dict(valid, name="Parent task")
            self.fields["fldHierarchy"] = dict(valid, name="Archived parent")
            self.view_hierarchies["vewDemo"] = "fldHierarchy"
            self.update_config(parentRecord="fldParent")

        def two_hierarchy_candidates():
            self.fields["fldParentA"] = dict(valid, name="Parent A")
            self.fields["fldParentB"] = dict(valid, name="Parent B")
            self.fields["fldDeps"] = dict(
                name=reset.UI["fields"]["dependencies"], type="link",
                link_table="tblDemo", bidirectional=False, multiple=False)
            self.views.append({"view_id": "vewOther", "view_type": "grid"})
            self.view_hierarchies.update(
                vewDemo="fldParentA", vewOther="fldParentB")

        cases = [
            (configure_missing, "Cannot verify the configured parent record"),
            (configure_title, "Conflicting parent record mapping"),
            (configure_text, "Conflicting parent record mapping"),
            (configure_multiple, "Conflicting parent record mapping"),
            (configure_bidirectional, "Conflicting parent record mapping"),
            (configure_other_table, "Conflicting parent record mapping"),
            (configure_conflicting_metadata, "Conflicting parent record mapping"),
            (configure_shared_dependency, "Conflicting issueTracker.fields mapping"),
            (two_named_parents, "Conflicting parent record columns"),
            (named_parent_invalid, "Conflicting parent record column"),
            (named_parent_multiple, "Conflicting parent record column"),
            (named_parent_other_table, "Conflicting parent record column"),
            (named_parent_and_renamed_hierarchy, "Conflicting parent record candidates"),
            (configured_parent_and_renamed_hierarchy, "Conflicting parent record candidates"),
            (two_hierarchy_candidates, "Conflicting parent record candidates"),
        ]
        for arrange, message in cases:
            with self.subTest(message=message, arrange=arrange.__name__):
                self.setUp()
                arrange()
                with self.assertRaisesRegex(ValueError, message):
                    self.apply()
                self.assertFalse(self.writes)
                self.assertEqual(self.path.read_text(), self.original)

    def test_parent_record_reuse_preserves_other_same_table_relations(self):
        original_parent = dict(
            name=reset.UI["fields"]["parentRecord"], type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        other_up = dict(
            name="Archived parent", type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        other_custom = dict(
            name="Related record", type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.fields.update(
            fldParent=copy.deepcopy(original_parent),
            fldUp=copy.deepcopy(other_up),
            fldCustom=copy.deepcopy(other_custom))
        self.update_config(parentRecord="fldParent")
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["parentRecord"], "fldParent")
        self.assertEqual(len(fields), 12)
        for ident, expected in (("fldParent", original_parent),
                                ("fldUp", other_up), ("fldCustom", other_custom)):
            with self.subTest(ident=ident):
                self.assertIn(ident, self.fields)
                self.assertEqual(self.fields[ident], expected)
                self.assertNotIn(ident, self.deleted)

    def test_preview_digest_binds_parent_record_candidate(self):
        self.fields["fldHierarchy"] = dict(
            name="Parent task", type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.fields["fldHierarchy2"] = dict(
            name="Other parent", type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.view_hierarchies["vewDemo"] = "fldHierarchy"
        digest = reset.reset(self.path)
        self.view_hierarchies["vewDemo"] = "fldHierarchy2"
        with self.assertRaisesRegex(ValueError, "Preview mismatch"):
            reset.reset(self.path, digest)
        self.assertFalse(self.writes)
        self.assertEqual(self.path.read_text(), self.original)

    def test_parent_field_requires_strict_flags_and_table_ownership(self):
        base = dict(name=reset.UI["fields"]["parentRecord"], type="link", link_table="tblDemo",
                    bidirectional=False, multiple=False)
        invalid = (
            dict(base, is_primary=0),
            dict(base, bidirectional=0),
            dict(base, multiple=0),
            dict(base, table_id="tblOther"),
            dict(base, tableId="tblOther"),
            dict(base, table_id="tblDemo", tableId="tblOther"),
        )
        for definition in invalid:
            with self.subTest(definition=definition):
                self.setUp()
                self.fields["fldParent"] = definition
                with self.assertRaisesRegex(ValueError, "Conflicting parent record column"):
                    self.apply()
                self.assertFalse(self.writes)
                self.assertEqual(self.path.read_text(), self.original)
        for definition in (
                dict(base, name="Supervisor", multiple=0),
                dict(base, name="Supervisor", table_id="tblOther"),
                dict(base, name="Supervisor", tableId="tblOther")):
            with self.subTest(mapped=definition):
                self.setUp()
                self.fields["fldParent"] = definition
                self.update_config(parentRecord="fldParent")
                with self.assertRaisesRegex(ValueError, "Conflicting parent record mapping"):
                    self.apply()
                self.assertFalse(self.writes)
                self.assertEqual(self.path.read_text(), self.original)
        self.setUp()
        self.fields["fldParent"] = dict(
            base, table_id="tblDemo", tableId="tblDemo", is_primary=False)
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["parentRecord"], "fldParent")
        self.assertEqual(len(fields), 12)

    def test_other_view_hierarchy_field_requires_valid_parent_metadata(self):
        valid = dict(name="Supervisor", type="link", link_table="tblDemo",
                     bidirectional=False, multiple=False)
        for metadata in (
                dict(multiple=0),
                dict(bidirectional=0),
                dict(is_primary=0),
                dict(table_id="tblOther"),
                dict(tableId="tblOther")):
            with self.subTest(metadata=metadata):
                self.setUp()
                self.fields["fldDeps"] = dict(
                    name=reset.UI["fields"]["dependencies"], type="link",
                    link_table="tblDemo", bidirectional=False)
                self.fields["fldHierarchy"] = dict(valid, **metadata)
                self.views.append({"view_id": "vewOther", "view_type": "grid"})
                self.view_hierarchies.update(
                    vewDemo=None, vewOther="fldHierarchy")
                with self.assertRaisesRegex(ValueError, "Conflicting hierarchy field"):
                    self.apply()
                self.assertFalse(self.writes)
                self.assertEqual(self.path.read_text(), self.original)

    def test_unverified_same_table_parent_candidates_stop_without_extra_view_reads(self):
        valid = dict(type="link", link_table="tblDemo",
                     bidirectional=False, multiple=False)
        scenarios = (
            {"fldRenamed": dict(valid, name="Parent task")},
            {"fldUnknown": dict(valid, name="Related record")},
            {"fldParent": dict(valid, name=reset.UI["fields"]["parentRecord"]),
             "fldUnknown": dict(valid, name="Related record")},
        )
        for scenario in scenarios:
            with self.subTest(scenario=sorted(scenario)):
                self.setUp()
                self.fields.update(copy.deepcopy(scenario))
                self.views.append({"view_id": "vewOther", "view_type": "grid"})
                self.view_hierarchies.update(
                    vewDemo=None, vewOther="fldRenamed")
                with self.assertRaisesRegex(
                        ValueError,
                        "Unverified same-table parent relation candidate.*"
                        "configure issueTracker.fields.parentRecord explicitly"):
                    self.apply()
                self.assertFalse(self.writes)
                self.assertEqual(self.path.read_text(), self.original)
                self.assertEqual(self.hierarchy_calls, ["vewDemo"])
                self.assertFalse(self.view_list_calls)
                self.assertTrue(set(scenario) <= set(self.fields))

    def test_conflicting_parent_table_ownership_stops_before_writes(self):
        base = dict(name="Parent task", type="link", link_table="tblDemo",
                    bidirectional=False, multiple=False)
        scenarios = (
            dict(base, table_id="tblOther"),
            dict(base, tableId="tblOther"),
            dict(base, table_id="tblDemo", tableId="tblOther"),
            dict(base, name="Related record", tableId="tblOther"),
        )
        for definition in scenarios:
            with self.subTest(definition=definition):
                self.setUp()
                self.fields["fldParent"] = definition
                with self.assertRaisesRegex(
                        ValueError,
                        "Conflicting parent record field ownership before resetting"):
                    self.apply()
                self.assertFalse(self.writes)
                self.assertEqual(self.path.read_text(), self.original)
                self.assertIn("fldParent", self.fields)

    def test_known_dependency_is_excluded_from_unverified_parent_candidates(self):
        self.fields["fldDeps"] = dict(
            name=reset.UI["fields"]["dependencies"], type="link",
            link_table="tblDemo", bidirectional=False, multiple=False)
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["dependencies"], "fldDeps")
        self.assertEqual(len(fields), 12)
        self.assertIn("fldDeps", self.fields)
        self.assertNotIn("fldDeps", self.deleted)

    def test_unique_verified_hierarchy_reuses_alongside_unknown_same_table_relation(self):
        valid = dict(type="link", link_table="tblDemo",
                     bidirectional=False, multiple=False)
        self.fields["fldHierarchy"] = dict(valid, name="Parent task")
        self.fields["fldUnknown"] = dict(valid, name="Related record")
        self.view_hierarchies["vewDemo"] = "fldHierarchy"
        preview = reset.reset(self.path)
        self.assertFalse(self.writes)
        self.assertEqual(self.hierarchy_calls, ["vewDemo"])
        self.assertFalse(self.view_list_calls)
        reset.reset(self.path, preview)
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["parentRecord"], "fldHierarchy")
        self.assertEqual(len(fields), 12)
        for ident in ("fldHierarchy", "fldUnknown"):
            with self.subTest(ident=ident):
                self.assertIn(ident, self.fields)
                self.assertNotIn(ident, self.deleted)

    def test_other_view_verified_hierarchy_is_reused_with_dependency_candidate(self):
        valid = dict(type="link", link_table="tblDemo",
                     bidirectional=False, multiple=False)
        self.fields["fldDeps"] = dict(
            name=reset.UI["fields"]["dependencies"], **valid)
        self.fields["fldHierarchy"] = dict(valid, name="Parent task")
        self.views.append({"view_id": "vewOther", "view_type": "grid"})
        self.view_hierarchies.update(vewDemo=None, vewOther="fldHierarchy")
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["dependencies"], "fldDeps")
        self.assertEqual(fields["parentRecord"], "fldHierarchy")
        self.assertEqual(len(fields), 12)
        self.assertNotIn("fldHierarchy", self.deleted)

    def test_non_parent_same_table_links_are_protected_without_blocking_creation(self):
        self.fields["fldMany"] = dict(
            name="Multiple links", type="link", link_table="tblDemo",
            bidirectional=False, multiple=True)
        self.fields["fldTwoWay"] = dict(
            name="Bidirectional link", type="link", link_table="tblDemo",
            bidirectional=True, multiple=False)
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(len(fields), 12)
        self.assertNotIn(fields["parentRecord"], ("fldMany", "fldTwoWay"))
        for ident in ("fldMany", "fldTwoWay"):
            with self.subTest(ident=ident):
                self.assertIn(ident, self.fields)
                self.assertNotIn(ident, self.deleted)

    def test_invalid_parent_record_mapping_stops_before_remote_access(self):
        for mutate in (
            lambda fields: fields.update(parentRecord="bad id"),
            lambda fields: fields.update(parentRecord="bad id!"),
            lambda fields: fields.update(parentRecord=fields["status"]),
        ):
            with self.subTest():
                config = json.loads(self.original)
                mutate(config["issueTracker"]["fields"])
                self.path.write_text(json.dumps(config))
                with self.assertRaisesRegex(ValueError, "fields"):
                    reset.reset(self.path)
                reset.call.assert_not_called()
                self.assertEqual(json.loads(self.path.read_bytes()),
                                 json.loads(json.dumps(config)))

    def test_protected_text_column_conflicts_with_renamed_primary(self):
        self.fields["fldHierarchy"] = dict(
            name=reset.UI["fields"]["title"], type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.view_hierarchies["vewDemo"] = "fldHierarchy"
        before = copy.deepcopy(self.fields)
        with self.assertRaisesRegex(ValueError, "Conflicting title"):
            self.apply()
        self.assertFalse(self.writes)
        self.assertEqual(self.fields, before)
        self.assertEqual(self.path.read_text(), self.original)

    def test_protected_status_name_conflicts_with_existing_standard_status(self):
        status = reset.schema("tblDemo")["status"]
        self.fields["fldStatus"] = dict(status)
        self.fields["fldHierarchy"] = dict(
            name=reset.UI["fields"]["status"], type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.view_hierarchies["vewDemo"] = "fldHierarchy"
        before = copy.deepcopy(self.fields)
        with self.assertRaisesRegex(ValueError, "Conflicting status"):
            self.apply()
        self.assertFalse(self.writes)
        self.assertEqual(self.fields, before)
        self.assertEqual(self.path.read_text(), self.original)

    def test_other_view_hierarchy_named_dependency_candidate_stops_reset(self):
        self.fields["fldHierarchy"] = dict(
            name=reset.UI["fields"]["dependencies"], type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.views = [
            {"view_id": "vewDemo", "view_type": "grid"},
            {"view_id": "vewOther", "view_type": "grid"},
        ]
        self.view_hierarchies = {"vewDemo": None, "vewOther": "fldHierarchy"}
        with self.assertRaisesRegex(ValueError, "Conflicting dependency"):
            self.apply()
        self.assertFalse(self.writes)
        self.assertIn("fldHierarchy", self.fields)
        self.assertIn("vewOther", self.hierarchy_calls)
        self.assertEqual(self.view_list_calls, [(0, 100)])

    def test_mapped_dependency_in_other_view_hierarchy_stops_reset(self):
        self.fields["fldHierarchy"] = dict(
            name="依赖", type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.update_config(dependencies="fldHierarchy")
        self.views = [
            {"view_id": "vewDemo", "view_type": "grid"},
            {"view_id": "vewOther", "view_type": "grid"},
        ]
        self.view_hierarchies = {"vewDemo": None, "vewOther": "fldHierarchy"}
        with self.assertRaisesRegex(ValueError, "Hierarchy field conflicts"):
            self.apply()
        self.assertFalse(self.writes)
        self.assertIn("fldHierarchy", self.fields)

    def test_preserves_same_table_links_without_reliable_target_metadata(self):
        self.fields["fldUnknown"] = dict(name="上级记录", type="link")
        self.fields["fldConflict"] = dict(
            name="关联记录", type="link", link_table="tblDemo",
            link_table_id="tblOther", bidirectional=False)
        self.fields["fldWhitespace"] = dict(name="空白关联", type="link", link_table=" ")
        self.fields["fldObjectConflict"] = dict(
            name="对象冲突", type="link",
            link_table={"table_id": "tblOther", "id": "tblDemo"})
        self.views = [
            {"view_id": "vewDemo", "view_type": "grid"},
            {"view_id": "vewOther", "view_type": "grid"},
            {"view_id": "vewWhitespace", "view_type": "grid"},
            {"view_id": "vewObjectConflict", "view_type": "grid"},
        ]
        self.view_hierarchies = {
            "vewDemo": None,
            "vewOther": "fldUnknown",
            "vewWhitespace": "fldWhitespace",
            "vewObjectConflict": "fldObjectConflict",
        }
        preview = reset.reset(self.path)
        self.assertFalse(self.writes)
        self.assertFalse(self.view_list_calls)
        self.assertEqual(self.hierarchy_calls, ["vewDemo"])
        reset.reset(self.path, preview)
        for ident in ("fldUnknown", "fldConflict", "fldWhitespace", "fldObjectConflict"):
            with self.subTest(ident=ident):
                self.assertIn(ident, self.fields)
                self.assertNotIn(ident, self.deleted)

    def test_standard_link_table_shapes_are_recognized(self):
        self.fields["fldDeps"] = dict(
            name=reset.UI["fields"]["dependencies"], type="link",
            link_table={"id": "tblDemo"}, bidirectional=False)
        self.fields["fldUp"] = dict(
            name="上级记录", type="link",
            link_table={"table_id": "tblDemo"}, bidirectional=False, multiple=False)
        self.fields["fldBoth"] = dict(
            name="双重关联", type="link", link_table="tblDemo",
            link_table_id={"id": "tblDemo"}, bidirectional=False)
        self.update_config(dependencies="fldDeps", parentRecord="fldUp")
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["dependencies"], "fldDeps")
        self.assertEqual(fields["parentRecord"], "fldUp")
        self.assertIn("fldUp", self.fields)
        self.assertIn("fldBoth", self.fields)
        self.assertNotIn("fldUp", self.deleted)
        self.assertNotIn("fldBoth", self.deleted)

    def test_invalid_dependency_target_metadata_is_rejected(self):
        for metadata in (
            {"link_table": " "},
            {"link_table": {"table_id": "tblOther", "id": "tblDemo"}},
        ):
            with self.subTest(metadata=metadata):
                self.setUp()
                self.fields["fldDeps"] = dict(
                    name=reset.UI["fields"]["dependencies"], type="link",
                    bidirectional=False, **metadata)
                with self.assertRaisesRegex(ValueError, "Conflicting dependency"):
                    self.apply()
                self.assertFalse(self.writes)
                self.assertIn("fldDeps", self.fields)

    def test_reuses_real_dependency_and_protects_other_same_table_relations(self):
        self.fields["fldDeps"] = dict(
            name=reset.UI["fields"]["dependencies"], type="link", link_table="tblDemo",
            bidirectional=False)
        self.fields["fldUp"] = dict(
            name="上级记录", type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.fields["fldParent"] = dict(
            name=reset.UI["fields"]["parentRecord"], type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.update_config(dependencies="fldDeps", parentRecord="fldParent")
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["dependencies"], "fldDeps")
        self.assertEqual(fields["parentRecord"], "fldParent")
        self.assertEqual(self.fields["fldDeps"]["name"], "前置任务")
        self.assertIn("fldUp", self.fields)
        self.assertEqual(len(fields), 12)
        self.assertNotIn("fldUp", self.deleted)

    def test_explicit_mapped_dependency_reuses_custom_column(self):
        self.fields["fldDeps"] = dict(
            name="依赖关系", type="link", link_table="tblDemo",
            bidirectional=False)
        self.update_config(dependencies="fldDeps")
        self.apply()
        fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
        self.assertEqual(fields["dependencies"], "fldDeps")
        self.assertEqual(self.fields["fldDeps"]["name"], "依赖关系")
        self.assertEqual(len(fields), 12)

    def test_view_list_continues_by_total_when_has_more_is_missing(self):
        self.fields["fldDeps"] = dict(
            name=reset.UI["fields"]["dependencies"], type="link", link_table="tblDemo",
            bidirectional=False)
        self.views = [{"view_id": "vewDemo", "view_type": "grid"}]
        self.views.extend({"view_id": f"vewForm{index}", "view_type": "form"}
                          for index in range(100))
        self.view_list_calls.clear()
        preview = reset.reset(self.path)
        self.assertEqual(self.view_list_calls, [(0, 100), (100, 100)])
        self.assertFalse(self.writes)
        self.assertIsNotNone(preview)

    def test_view_read_failure_stops_before_deletion(self):
        self.fields["fldOld"] = dict(name="Old", type="text")
        self.hierarchy_error["vewDemo"] = ValueError("permission denied")
        with self.assertRaisesRegex(ValueError, "permission denied"):
            self.apply()
        self.assertFalse(self.writes)
        self.assertEqual(self.path.read_text(), self.original)
        del self.hierarchy_error["vewDemo"]
        self.view_hierarchies["vewDemo"] = "fldMissing"
        with self.assertRaisesRegex(ValueError, "hierarchy"):
            self.apply()
        self.assertFalse(self.writes)

    def test_preview_digest_binds_protected_hierarchy_fields(self):
        self.fields["fldA"] = dict(
            name="上级A", type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.fields["fldB"] = dict(
            name="上级B", type="link", link_table="tblDemo",
            bidirectional=False, multiple=False)
        self.view_hierarchies["vewDemo"] = "fldA"
        digest = reset.reset(self.path)
        self.view_hierarchies["vewDemo"] = "fldB"
        with self.assertRaisesRegex(ValueError, "Preview mismatch"):
            reset.reset(self.path, digest)
        self.assertFalse(self.writes)
        self.assertEqual(self.path.read_text(), self.original)


if __name__ == "__main__":
    unittest.main()

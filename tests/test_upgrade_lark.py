"""Offline checks for in-place task table upgrades."""

from copy import deepcopy
import hashlib
import importlib.util
import json
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "plugins/bottack/skills/setup-bot/scripts/upgrade_lark.py"
SPEC = importlib.util.spec_from_file_location("upgrade_lark", SCRIPT)
remote = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(remote)
SCHEMA = Path(__file__).resolve().parents[1] / "plugins/bottack/skills/setup-bot/assets/config.schema.json"
HAS_PARENT_SCHEMA = "parentRecord" in json.loads(SCHEMA.read_bytes())["properties"][
    "issueTracker"]["properties"]["fields"]["properties"]


class StatusUpgradeTests(unittest.TestCase):
    def setUp(self):
        root = tempfile.TemporaryDirectory()
        self.addCleanup(root.cleanup)
        self.project = Path(root.name)
        self.path = self.project / ".bottack/config.json"
        self.path.parent.mkdir()
        self.original = b'{"old":true}'
        self.path.write_bytes(self.original)
        self.states = dict(remote.STATES)
        del self.states["awaiting_merge"]
        self.states["ready"] = "optCustom"
        self.config = {
            "envFile": ".bottack/.env",
            "issueTracker": dict(
                provider="lark-base", identity="bot", baseToken="base", tableId="tblOne",
                app=dict(appIdEnv="${APP_ID}", appSecretEnv="${APP_SECRET}"),
                fields=dict(status="fldOne"), states=self.states),
        }
        self.args = (self.project, self.config, self.original)
        options = [{"name": "Extra", "color": 1, "id": "optExtra"},
                   {"name": "Custom", "id": "optCustom", "color": 3}]
        options.extend({"name": value} for key, value in self.states.items() if key != "ready")
        self.field = dict(id="fldOne", name="Workflow", type="select", options=options,
                          multiple=False, description="Keep this")
        self.columns = [dict(id="fldType", **deepcopy(remote.TASK_TYPE)),
                        dict(id="fldParent", name=remote.PARENT_RECORD["name"], type="link",
                             link_table="tblOne", bidirectional=False, multiple=False),
                        dict(id="fldUser", **deepcopy(remote.USER_ATTACHMENT))]
        self.creates = []
        self.writes = []
        self.commands = []
        mock = patch.object(remote.subprocess, "run", side_effect=self.bot)
        self.run_bot = mock.start()
        self.addCleanup(mock.stop)

    def bot(self, command, **kwargs):
        self.assertNotIn("view", " ".join(command))
        self.commands.append(command)
        self.assertEqual(command[2], str(remote.BOT))
        config = Path(command[command.index("--project") + 1]) / ".bottack/config.json"
        self.assertNotEqual(config, self.path)
        raw = config.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), command[command.index("--config-sha256") + 1])
        self.settings = json.loads(raw)
        self.assertEqual(self.settings["issueTracker"]["identity"], "bot")
        self.assertEqual(self.settings["issueTracker"]["app"],
                         self.config["issueTracker"]["app"])
        self.assertTrue(all(value.startswith("${") and value.endswith("}")
                            for value in self.settings["issueTracker"]["app"].values()))
        self.assertTrue(Path(self.settings["envFile"]).is_absolute())
        op = command[command.index("base") + 1]
        if op == "+field-list":
            self.assertNotIn("--field-id", command)
            data = {"fields": [self.field, *self.columns]}
        elif op == "+field-create":
            self.assertNotIn("--field-id", command)
            fields = json.loads(command[command.index("--json") + 1])
            self.assertIn(fields, ([remote.TASK_TYPE], [remote.USER_ATTACHMENT],
                                   [dict(remote.PARENT_RECORD, link_table="tblOne")]))
            self.creates.extend(fields)
            ident = "fldCreated" if len(self.creates) == 1 else f"fldCreated{len(self.creates)}"
            self.columns.append(dict(field_id=ident, **fields[0]))
            data = {}
        elif op == "+field-get":
            self.assertEqual(command[command.index("--field-id") + 1], "fldOne")
            data = {"field": self.field}
        else:
            self.assertEqual(op, "+field-update")
            self.assertIn("--yes", command)
            field_id = command[command.index("--field-id") + 1]
            target = json.loads(command[command.index("--json") + 1])
            self.writes.append(target)
            if field_id == "fldOne":
                self.field.update(target)
                self.field["options"][-1]["id"] = "optNew"
            else:
                column = next(item for item in self.columns
                              if item.get("id", item.get("field_id")) == field_id)
                column.update(target)
                column["id"] = field_id
                if column.get("options") and "id" not in column["options"][-1]:
                    column["options"][-1]["id"] = "optAppended"
            data = {}
        return subprocess.CompletedProcess(command, 0, json.dumps(dict(ok=True, identity="bot", data=data)))

    def test_preview_then_append_once_preserves_options_and_custom_mapping(self):
        before = deepcopy(self.field)
        plan = remote.plan(*self.args)
        self.assertTrue(plan["changed"])
        self.assertFalse(self.writes)
        self.assertEqual(self.settings["issueTracker"]["app"], self.config["issueTracker"]["app"])
        self.assertEqual(self.settings["envFile"], str((self.project / ".bottack/.env").resolve()))
        self.assertNotIn("${", json.dumps(plan))
        self.assertEqual(self.states["ready"], "optCustom")
        self.assertEqual(self.states["awaiting_merge"], remote.STATES["awaiting_merge"])
        remote.apply(*self.args, plan)
        self.assertEqual(self.field["options"][:-1], before["options"])
        self.assertEqual(self.field["options"][-1]["name"], remote.STATES["awaiting_merge"])
        self.assertEqual(self.writes[0]["description"], before["description"])
        self.assertNotIn("id", self.writes[0])
        again = remote.plan(*self.args)
        self.assertFalse(again["changed"])
        self.assertEqual(again["actions"], [])
        remote.apply(*self.args, again)
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_missing_or_invalid_credentials_stop_before_remote_calls(self):
        cases = [
            lambda c: c["issueTracker"].pop("app"),
            lambda c: c.pop("envFile"),
            lambda c: c["issueTracker"].update(app=None),
            lambda c: c["issueTracker"]["app"].update(appSecretEnv="${APP_ID}"),
            lambda c: c["issueTracker"]["app"].update(appIdEnv="literal"),
            lambda c: c.update(envFile="${ENV_FILE}"),
            lambda c: c.update(envFile=" "),
        ]
        for index, change in enumerate(cases):
            with self.subTest(index=index):
                self.setUp()
                change(self.config)
                mapping = deepcopy(self.config["issueTracker"].get("fields"))
                with self.assertRaises(ValueError):
                    remote.plan(*self.args)
                self.assertEqual(self.config["issueTracker"].get("fields"), mapping)
                self.assertEqual(self.commands, [])
                self.assertFalse(self.creates or self.writes)
                self.assertEqual(self.path.read_bytes(), self.original)

    def test_credentials_are_passed_by_reference_without_secrets(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        remote.plan(*self.args)
        command = " ".join(" ".join(item) if isinstance(item, list) else str(item)
                           for item in self.commands[0])
        for secret in ("APP_SECRET_VALUE", "SECRET", "TOKEN"):
            self.assertNotIn(secret, command)
        raw = json.dumps(self.settings)
        self.assertIn("${APP_SECRET}", raw)
        self.assertNotIn("APP_SECRET_VALUE", command + raw)
        self.assertFalse(list(self.project.rglob("*.env")))
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_existing_option_repairs_only_mapping_with_migrated_credentials(self):
        self.path.rename(self.path.with_name("models.json"))
        self.config["envFile"] = ".env.local"
        self.config["issueTracker"]["app"] = dict(appIdEnv="${APP_ID}", appSecretEnv="${APP_SECRET}")
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        plan = remote.plan(*self.args)
        self.assertFalse(plan["changed"])
        self.assertTrue(plan["actions"])
        self.assertNotIn("APP_SECRET", json.dumps(plan))
        self.assertEqual(self.settings["envFile"], str((self.project / ".env.local").resolve()))
        self.assertFalse(self.path.exists())
        self.assertFalse(self.writes)

    @unittest.skipUnless(HAS_PARENT_SCHEMA, "Frozen parentRecord config schema is required to save a mapping")
    def test_upgrade_legacy_project_and_verify_saved_id(self):
        spec = importlib.util.spec_from_file_location("upgrade", SCRIPT.with_name("upgrade.py"))
        upgrade = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(upgrade)
        config = deepcopy(upgrade.DEFAULTS)
        tracker = config["issueTracker"]
        tracker.pop("app")
        tracker.update(self.config["issueTracker"], url="https://example.com", viewId="view")
        tracker["fields"] = {key: key for key in remote.UI["fields"]
                             if key not in ("taskType", "userAttachments", "parentRecord")}
        tracker["fields"]["status"] = "fldOne"
        self.columns.clear()
        original = json.dumps(config).encode()
        self.path.write_bytes(original)
        preview = upgrade.upgrade(self.project)
        self.assertTrue(preview["remote"]["createTaskType"])
        self.assertTrue(preview["remote"]["createParentRecord"])
        self.assertEqual(original, self.path.read_bytes())
        self.assertFalse(self.creates or self.writes)
        result = upgrade.upgrade(self.project, preview["digest"])
        self.assertEqual(Path(result["backup"]).read_bytes(), original)
        saved = json.loads(self.path.read_bytes())
        self.assertEqual(saved["issueTracker"]["fields"],
                         dict(tracker["fields"], taskType="fldCreated",
                              userAttachments="fldCreated2", parentRecord="fldCreated3"))
        self.assertFalse(upgrade.upgrade(self.project)["changed"])
        self.assertEqual(len(self.creates), 3)
        self.assertEqual(self.creates[-1], dict(remote.PARENT_RECORD, link_table="tblOne"))
        self.assertEqual(len(self.writes), 1)

    def test_existing_type_reuses_id_without_reordering_options(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.columns[0]["options"].reverse()
        before = deepcopy(self.columns)
        plan = remote.plan(*self.args)
        self.assertFalse(plan["changed"])
        self.assertEqual(self.config["issueTracker"]["fields"]["taskType"], "fldType")
        self.assertEqual(self.columns, before)
        self.assertFalse(self.writes or self.creates)

    def test_mapped_custom_named_task_type_is_updated_by_id(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        options = [{"name": "需求", "id": "optNeed", "color": 3},
                   {"name": "缺陷", "id": "optBug", "color": 1}]
        self.columns[0] = dict(id="fldType", name="类别", type="select", multiple=False,
                               description="Keep custom column name", options=deepcopy(options))
        self.config["issueTracker"]["fields"]["taskType"] = "fldType"
        before = deepcopy(self.columns[0])
        plan = remote.plan(*self.args)
        self.assertTrue(plan["changed"])
        self.assertTrue(plan["updateTaskType"])
        self.assertEqual(self.columns[0], before)
        self.assertFalse(self.writes or self.creates)
        remote.apply(*self.args, plan)
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.writes[0]["name"], "类别")
        self.assertEqual(self.columns[0]["name"], "类别")
        self.assertEqual(self.columns[0]["description"], before["description"])
        self.assertEqual(self.columns[0]["options"][:2], before["options"])
        self.assertEqual(self.columns[0]["options"][-1]["name"], "任务")
        self.assertEqual(self.config["issueTracker"]["fields"]["taskType"], "fldType")
        self.assertEqual(self.path.read_bytes(), self.original)
        again = remote.plan(*self.args)
        self.assertFalse(again["changed"])
        self.assertFalse(again["updateTaskType"])
        self.assertEqual(len(self.writes), 1)
        self.assertFalse(self.creates)

    def test_mapped_custom_task_type_conflicts_stop_before_writes(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.columns[0] = dict(id="fldType", name="类别", type="select", multiple=False,
                               options=[{"name": "缺陷"}, {"name": "需求"}])
        mapping = self.config["issueTracker"]["fields"]
        mapping["taskType"] = "fldType"
        original_columns = deepcopy(self.columns)

        self.columns.append(dict(id="fldDuplicate", **deepcopy(remote.TASK_TYPE)))
        with self.assertRaisesRegex(ValueError, "Ambiguous or invalid task type"):
            remote.plan(*self.args)
        self.assertEqual(self.columns[:-1], original_columns)
        self.columns.pop()

        for key in ("status", "dependencies", "userAttachments"):
            with self.subTest(conflict=key):
                self.setUp()
                self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
                self.columns[0] = dict(id="fldType", name="类别", type="select", multiple=False,
                                       options=[{"name": "缺陷"}, {"name": "需求"}])
                if key == "status":
                    self.config["issueTracker"]["fields"]["taskType"] = "fldOne"
                else:
                    self.config["issueTracker"]["fields"]["taskType"] = "fldType"
                    self.config["issueTracker"]["fields"][key] = "fldType"
                with self.assertRaisesRegex(ValueError, "Conflicting issueTracker.fields"):
                    remote.plan(*self.args)
                self.assertFalse(self.writes or self.creates)

        self.setUp()
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.columns[0] = dict(id="fldType", name=remote.UI["fields"]["status"],
                               type="select", multiple=False,
                               options=[{"name": "缺陷"}, {"name": "需求"}])
        self.config["issueTracker"]["fields"]["taskType"] = "fldType"
        with self.assertRaisesRegex(ValueError, "Conflicting task type column name"):
            remote.plan(*self.args)
        self.assertFalse(self.writes or self.creates)

    def test_mapped_custom_task_type_readback_uses_same_identifier(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.columns[0] = dict(id="fldType", name="类别", type="select", multiple=False,
                               options=[{"name": "缺陷"}, {"name": "需求"}])
        self.config["issueTracker"]["fields"]["taskType"] = "fldType"
        plan = remote.plan(*self.args)

        def rename_readback(command, **kwargs):
            reply = self.bot(command, **kwargs)
            if "+field-update" in command:
                self.columns[0]["name"] = "任务类型"
            return reply

        self.run_bot.side_effect = rename_readback
        with self.assertRaisesRegex(ValueError, "Task type field verification failed"):
            remote.apply(*self.args, plan)
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.path.read_bytes(), self.original)

        self.setUp()
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.columns[0] = dict(id="fldType", name="类别", type="select", multiple=False,
                               options=[{"name": "缺陷"}, {"name": "需求"}])
        self.config["issueTracker"]["fields"]["taskType"] = "fldType"
        plan = remote.plan(*self.args)

        def duplicate_readback(command, **kwargs):
            reply = self.bot(command, **kwargs)
            if "+field-update" in command:
                self.columns.append(dict(id="fldDuplicate", **deepcopy(remote.TASK_TYPE)))
            return reply

        self.run_bot.side_effect = duplicate_readback
        with self.assertRaisesRegex(ValueError, "Ambiguous or invalid task type"):
            remote.apply(*self.args, plan)
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_task_type_conflicts_stop_upgrade(self):
        for changes in (dict(type="text"), dict(id="fldOne"), dict(is_primary=True), dict(multiple=True),
                        dict(options=[dict(name="other")]), dict(options=[])):
            with patch.dict(self.columns[0], changes), self.assertRaises(ValueError):
                remote.plan(*self.args)
        with patch.dict(self.config["issueTracker"]["fields"], taskType="stale"):
            with self.assertRaises(ValueError):
                remote.plan(*self.args)
        self.columns.append(dict(id="fldDuplicate", **remote.TASK_TYPE))
        with self.assertRaises(ValueError):
            remote.plan(*self.args)
        self.assertFalse(self.writes or self.creates)

    def test_type_added_between_preview_and_apply_stops_write(self):
        column = self.columns.pop(0)
        plan = remote.plan(*self.args)
        self.columns.insert(0, column)
        with self.assertRaises(ValueError):
            remote.apply(*self.args, plan)
        self.assertFalse(self.writes or self.creates)

    def test_partial_created_task_type_readback_does_not_save_mapping(self):
        self.columns.clear()
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        plan = remote.plan(*self.args)

        def partial(command, **kwargs):
            reply = self.bot(command, **kwargs)
            if "+field-create" in command:
                self.columns[-1]["options"] = self.columns[-1]["options"][:2]
            return reply

        self.run_bot.side_effect = partial
        with self.assertRaisesRegex(ValueError, "could not be verified"):
            remote.apply(*self.args, plan)
        self.assertEqual(self.creates, [remote.TASK_TYPE])
        self.assertNotIn("taskType", self.config["issueTracker"]["fields"])
        self.assertFalse(self.writes)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_missing_creation_readback_does_not_save_or_retry(self):
        self.columns.clear()
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        plan = remote.plan(*self.args)

        def missing(command, **kwargs):
            reply = self.bot(command, **kwargs)
            if "+field-create" in command:
                self.columns.clear()
            return reply

        self.run_bot.side_effect = missing
        with self.assertRaisesRegex(ValueError, "could not be verified"):
            remote.apply(*self.args, plan)
        self.assertEqual(self.creates, [remote.TASK_TYPE])
        self.assertNotIn("taskType", self.config["issueTracker"]["fields"])
        self.assertFalse(self.writes)

    def test_conflicts_never_write(self):
        for change in (dict(type="text"), dict(multiple=True), dict(id="other"), dict(options=None),
                       dict(name=remote.UI["fields"]["priority"]), dict(options=[dict(name="Other")]),
                       dict(options=[dict(name="x"), dict(name="x")])):
            with self.subTest(change=change), patch.dict(self.field, change), self.assertRaises(ValueError):
                remote.plan(*self.args)
        for bad in ("Custom", "Unresolved"):
            with self.subTest(bad=bad), patch.dict(self.states, pending=bad), self.assertRaises(ValueError):
                remote.plan(*self.args)
        self.assertFalse(self.writes)

    def test_recheck_detects_remote_or_local_change(self):
        plan = remote.plan(*self.args)
        self.field["options"][0]["color"] = 2
        with self.assertRaisesRegex(ValueError, "remote status"):
            remote.apply(*self.args, plan)
        self.path.write_bytes(b"{}")
        with self.assertRaisesRegex(ValueError, "Project settings"):
            remote.apply(*self.args, plan)
        self.assertFalse(self.writes)

    def test_preservation_failure_does_not_retry(self):
        plan = remote.plan(*self.args)

        def drift(command, **kwargs):
            reply = self.bot(command, **kwargs)
            if "+field-update" in command:
                self.field["options"][0].pop("id")
            return reply

        self.run_bot.side_effect = drift
        with self.assertRaisesRegex(ValueError, "verification failed"):
            remote.apply(*self.args, plan)
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_creates_missing_user_attachment_column_without_deleting_columns(self):
        self.columns = [column for column in self.columns if column["name"] != remote.USER_ATTACHMENT["name"]]
        before = deepcopy(self.columns)
        plan = remote.plan(*self.args)
        self.assertTrue(plan["createUserAttachments"])
        self.assertTrue(plan["changed"])
        self.assertIn("Create attachment field for issueTracker.fields.userAttachments", plan["actions"])
        remote.apply(*self.args, plan)
        self.assertEqual(self.creates, [remote.USER_ATTACHMENT])
        self.assertEqual(self.columns[:len(before)], before)
        self.assertEqual(self.config["issueTracker"]["fields"]["userAttachments"], "fldCreated")
        again = remote.plan(*self.args)
        self.assertFalse(again["changed"])
        self.assertFalse(again["createUserAttachments"])
        self.assertEqual(len(self.creates), 1)

    def test_reuses_verified_same_name_user_attachment_column(self):
        before = deepcopy(self.columns)
        plan = remote.plan(*self.args)
        self.assertFalse(plan["createUserAttachments"])
        self.assertIn("Map issueTracker.fields.userAttachments", plan["actions"])
        self.assertEqual(self.config["issueTracker"]["fields"]["userAttachments"], "fldUser")
        self.assertEqual(self.columns, before)
        self.assertFalse(self.creates)

    def test_explicit_user_attachment_mapping_reuses_existing_attachment_field(self):
        self.columns.append(dict(id="fldShots", name="截图", type="attachment"))
        self.config["issueTracker"]["fields"]["userAttachments"] = "fldShots"
        self.columns = [column for column in self.columns if column["id"] != "fldUser"]
        plan = remote.plan(*self.args)
        self.assertFalse(plan["createUserAttachments"])
        self.assertNotIn("Map issueTracker.fields.userAttachments", plan["actions"])
        self.assertEqual(self.config["issueTracker"]["fields"]["userAttachments"], "fldShots")
        self.assertFalse(self.creates)

    def test_other_attachment_name_is_not_bound_automatically(self):
        self.columns = [column for column in self.columns if column["id"] != "fldUser"]
        self.columns.append(dict(id="fldShots", name="截图", type="attachment"))
        plan = remote.plan(*self.args)
        self.assertTrue(plan["createUserAttachments"])
        remote.apply(*self.args, plan)
        self.assertEqual(self.creates, [remote.USER_ATTACHMENT])
        names = [column["name"] for column in self.columns]
        self.assertIn("截图", names)
        self.assertEqual(names.count(remote.USER_ATTACHMENT["name"]), 1)
        self.assertEqual(self.config["issueTracker"]["fields"]["userAttachments"], "fldCreated")

    def test_user_attachment_conflicts_stop_before_writes(self):
        cases = [
            lambda: self.columns.append(dict(id="fldDup", **deepcopy(remote.USER_ATTACHMENT))),
            lambda: self.columns.__setitem__(
                [i for i, c in enumerate(self.columns) if c["id"] == "fldUser"][0],
                dict(id="fldUser", name=remote.USER_ATTACHMENT["name"], type="text")),
            lambda: self.config["issueTracker"]["fields"].update(userAttachments="fldType"),
            lambda: self.config["issueTracker"]["fields"].update(userAttachments="fldMissing"),
            lambda: (self.config["issueTracker"]["fields"].update(
                userAttachments="fldUser", attachments="fldUser")),
        ]
        for change in cases:
            with self.subTest(index=cases.index(change)):
                self.setUp()
                change()
                with self.assertRaises(ValueError):
                    remote.plan(*self.args)
                self.assertFalse(self.writes or self.creates)

    def test_unknown_write_result_is_never_retried(self):
        plan = remote.plan(*self.args)
        self.run_bot.side_effect = lambda cmd, **kw: (
            subprocess.CompletedProcess(cmd, 1, b"") if "+field-update" in cmd else self.bot(cmd, **kw))
        with self.assertRaisesRegex(ValueError, "failed"):
            remote.apply(*self.args, plan)
        self.assertEqual(sum("+field-update" in c.args[0] for c in self.run_bot.call_args_list), 1)

    def test_existing_two_option_task_type_appends_task_preserving_options(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        before = [{"name": "需求", "id": "optNeed", "color": 3},
                  {"name": "缺陷", "id": "optBug", "color": 1}]
        self.columns[0]["options"] = deepcopy(before)
        self.columns[0]["description"] = "Keep type description"
        plan = remote.plan(*self.args)
        self.assertTrue(plan["updateTaskType"])
        self.assertFalse(plan["updateStatus"])
        self.assertIn("Append task type option", " ".join(plan["actions"]))
        self.assertEqual(self.columns[0]["options"], before)
        self.assertFalse(self.writes or self.creates)
        remote.apply(*self.args, plan)
        self.assertEqual(len(self.writes), 1)
        target = self.writes[0]
        self.assertEqual(target["options"][:2], before)
        self.assertEqual(target["options"][2]["name"], "任务")
        self.assertEqual(target["description"], "Keep type description")
        self.assertEqual(self.columns[0]["options"][:2], before)
        self.assertEqual(self.config["issueTracker"]["fields"]["taskType"], "fldType")
        self.assertFalse(self.creates)
        self.assertEqual(self.path.read_bytes(), self.original)
        again = remote.plan(*self.args)
        self.assertFalse(again["changed"])
        self.assertFalse(again["updateTaskType"])

    def test_task_type_concurrent_change_and_readback_failure_stop_writes(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        before = [{"name": "需求", "id": "optNeed", "color": 3},
                  {"name": "缺陷", "id": "optBug", "color": 1}]
        self.columns[0]["options"] = deepcopy(before)
        plan = remote.plan(*self.args)
        self.columns[0]["options"][0]["color"] = 9
        with self.assertRaises(ValueError):
            remote.apply(*self.args, plan)
        self.assertFalse(self.writes or self.creates)
        self.columns[0]["options"] = deepcopy(before)
        plan = remote.plan(*self.args)

        def drift(command, **kwargs):
            reply = self.bot(command, **kwargs)
            if "+field-update" in command:
                self.columns[0]["options"] = deepcopy(before)
            return reply

        self.run_bot.side_effect = drift
        with self.assertRaisesRegex(ValueError, "Task type field verification failed"):
            remote.apply(*self.args, plan)
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.assertFalse(self.creates)

    def test_partial_failure_does_not_repeat_completed_status_write(self):
        before = [{"name": "需求", "id": "optNeed", "color": 3},
                  {"name": "缺陷", "id": "optBug", "color": 1}]
        self.columns[0]["options"] = deepcopy(before)
        plan = remote.plan(*self.args)
        self.assertTrue(plan["updateStatus"])
        self.assertTrue(plan["updateTaskType"])
        attempts = {"task": 0}

        def fail_task(command, **kwargs):
            if "+field-update" in command \
                    and command[command.index("--field-id") + 1] == "fldType":
                attempts["task"] += 1
                return subprocess.CompletedProcess(command, 1, b"")
            return self.bot(command, **kwargs)

        self.run_bot.side_effect = fail_task
        with self.assertRaisesRegex(ValueError, "failed"):
            remote.apply(*self.args, plan)
        self.assertEqual(attempts["task"], 1)
        self.assertEqual(len(self.writes), 1)
        self.assertEqual(self.path.read_bytes(), self.original)
        self.run_bot.side_effect = self.bot
        again = remote.plan(*self.args)
        self.assertFalse(again["updateStatus"])
        self.assertTrue(again["updateTaskType"])
        self.assertTrue(again["changed"])
        remote.apply(*self.args, again)
        self.assertEqual(len(self.writes), 2)
        self.assertEqual(self.columns[0]["options"][-1]["name"], "任务")

    def test_existing_parent_record_is_mapped_without_modifying_columns(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.columns.append(dict(id="fldHierarchy", name=remote.UI["fields"]["dependencies"],
                                 type="link", link_table="tblOne", bidirectional=False,
                                 multiple=False))
        before = deepcopy(self.columns)
        plan = remote.plan(*self.args)
        self.assertFalse(plan["changed"])
        self.assertEqual(self.config["issueTracker"]["fields"]["parentRecord"], "fldParent")
        self.assertIn("Map issueTracker.fields.parentRecord", plan["actions"])
        remote.apply(*self.args, plan)
        self.assertEqual(self.columns, before)
        self.assertFalse(self.creates or self.writes)

    def test_legacy_config_without_parent_mapping_reuses_existing_column(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        before = deepcopy(self.columns)
        plan = remote.plan(*self.args)
        self.assertEqual(self.config["issueTracker"]["fields"]["parentRecord"], "fldParent")
        self.assertFalse(plan["createParentRecord"])
        self.assertIn("Map issueTracker.fields.parentRecord", plan["actions"])
        self.assertEqual(self.columns, before)
        self.assertFalse(self.creates or self.writes)
        remote.apply(*self.args, plan)
        again = remote.plan(*self.args)
        self.assertFalse(again["changed"])
        self.assertEqual(again["actions"], [])
        self.assertFalse(self.creates or self.writes)

    def test_valid_configured_parent_record_id_is_kept_without_rename(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.columns[1] = dict(id="fldParent", name="Supervisor", type="link",
                               link_table="tblOne", bidirectional=False, multiple=False,
                               description="Keep custom name")
        self.config["issueTracker"]["fields"]["parentRecord"] = "fldParent"
        before = deepcopy(self.columns)
        plan = remote.plan(*self.args)
        self.assertFalse(plan["changed"])
        self.assertEqual(self.config["issueTracker"]["fields"]["parentRecord"], "fldParent")
        self.assertNotIn("Map issueTracker.fields.parentRecord", plan["actions"])
        self.assertNotIn("Create link field", " ".join(plan["actions"]))
        self.assertEqual(self.columns, before)
        self.assertFalse(self.creates or self.writes)

    def test_missing_parent_record_creates_standard_link_column(self):
        self.columns = [column for column in self.columns
                        if column["name"] != remote.UI["fields"]["parentRecord"]]
        before = deepcopy(self.columns)
        plan = remote.plan(*self.args)
        self.assertTrue(plan["changed"])
        self.assertTrue(plan["createParentRecord"])
        self.assertIn("Create link field for issueTracker.fields.parentRecord", plan["actions"])
        self.assertNotIn("parentRecord", self.config["issueTracker"]["fields"])
        self.assertEqual(self.columns, before)
        self.assertFalse(self.creates or self.writes)
        remote.apply(*self.args, plan)
        self.assertEqual(self.creates[-1], dict(remote.PARENT_RECORD, link_table="tblOne"))
        created = self.config["issueTracker"]["fields"]["parentRecord"]
        self.assertEqual(created, "fldCreated")
        self.assertEqual(self.columns[:len(before)], before)
        again = remote.plan(*self.args)
        self.assertFalse(again["changed"])
        self.assertFalse(again["createParentRecord"])
        self.assertEqual(len(self.creates), 1)

    def test_existing_other_link_columns_are_not_adopted_or_renamed(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.columns[1] = dict(id="fldDeps", name=remote.UI["fields"]["dependencies"],
                               type="link", link_table="tblOne", bidirectional=False,
                               multiple=False)
        self.config["issueTracker"]["fields"]["dependencies"] = "fldDeps"
        before = deepcopy(self.columns)
        plan = remote.plan(*self.args)
        self.assertTrue(plan["createParentRecord"])
        self.assertNotIn("parentRecord", self.config["issueTracker"]["fields"])
        remote.apply(*self.args, plan)
        self.assertEqual(self.columns[:len(before)], before)
        self.assertEqual(self.creates, [dict(remote.PARENT_RECORD, link_table="tblOne")])
        self.assertEqual(self.config["issueTracker"]["fields"]["parentRecord"], "fldCreated")
        self.assertNotEqual(self.config["issueTracker"]["fields"]["parentRecord"],
                            self.config["issueTracker"]["fields"]["dependencies"])

    def test_parent_record_validation_does_not_read_or_require_a_view(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.config["issueTracker"]["viewId"] = "viewMissing"
        plan = remote.plan(*self.args)
        remote.apply(*self.args, plan)
        self.assertFalse(any("view" in " ".join(command) for command in self.commands))

    def test_parent_record_conflicts_stop_before_any_write(self):
        cases = [
            lambda: self.config["issueTracker"]["fields"].update(parentRecord="../bad"),
            lambda: self.config["issueTracker"]["fields"].update(parentRecord=1),
            lambda: self.config["issueTracker"]["fields"].update(parentRecord="fldMissing"),
            lambda: self.config["issueTracker"]["fields"].update(
                parentRecord="fldParent", dependencies="fldParent"),
            lambda: (self.config["issueTracker"]["fields"].update(parentRecord="fldParent"),
                     self.columns.append(dict(
                         id="fldOther", name=remote.UI["fields"]["parentRecord"],
                         type="link", link_table="tblOne", bidirectional=False,
                         multiple=False))),
            lambda: self.columns.append(dict(
                id="fldDup", name=remote.UI["fields"]["parentRecord"], type="link",
                link_table="tblOne", bidirectional=False, multiple=False)),
            lambda: self.columns[1].update(type="text"),
            lambda: self.columns[1].update(is_primary=True),
            lambda: self.columns[1].update(link_table="tblOther"),
            lambda: self.columns[1].update(link_table=None),
            lambda: self.columns[1].update(link_table="tblOne", link_table_id="tblOther"),
            lambda: self.columns[1].update(bidirectional=True),
            lambda: self.columns[1].update(multiple=True),
            lambda: self.columns[1].update(table_id="tblOther"),
            lambda: self.columns[1].update(tableId="tblOther"),
            lambda: self.columns[1].update(table_id="tblOne", tableId="tblOther"),
            lambda: self.columns[1].update(table_id=""),
            lambda: self.columns[1].update(
                table_id="tblOne", bidirectional=0),
            lambda: self.columns[1].update(
                tableId="tblOne", multiple="false"),
        ]
        for index, change in enumerate(cases):
            with self.subTest(index=index):
                self.setUp()
                self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
                change()
                keys = ("parentRecord", "dependencies")
                mapping = {key: self.config["issueTracker"]["fields"].get(key) for key in keys}
                with self.assertRaises(ValueError):
                    remote.plan(*self.args)
                self.assertFalse(self.creates or self.writes)
                self.assertEqual(
                    {key: self.config["issueTracker"]["fields"].get(key) for key in keys},
                    mapping)
        self.setUp()
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.columns[1]["link_table"] = "tblOther"
        with self.assertRaises(ValueError):
            remote.plan(*self.args)
        self.assertNotIn("parentRecord", self.config["issueTracker"]["fields"])
        self.assertFalse(self.creates or self.writes)

    def test_configured_parent_id_used_elsewhere_is_rejected(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.config["issueTracker"]["fields"].update(parentRecord="fldParent",
                                                     dependencies="fldParent")
        with self.assertRaisesRegex(ValueError, "Conflicting issueTracker.fields"):
            remote.plan(*self.args)
        self.setUp()
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.config["issueTracker"]["fields"].update(parentRecord="fldParent",
                                                     attachments="fldParent")
        with self.assertRaisesRegex(ValueError, "Conflicting issueTracker.fields"):
            remote.plan(*self.args)
        self.assertFalse(self.creates or self.writes)

    def test_parent_field_digest_change_and_race_stop_before_writes(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        plan = remote.plan(*self.args)
        self.columns[1]["description"] = "Changed after preview"
        with self.assertRaisesRegex(ValueError, "changed"):
            remote.apply(*self.args, plan)
        self.assertFalse(self.creates or self.writes)

        self.setUp()
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.columns = [column for column in self.columns
                        if column["name"] != remote.UI["fields"]["parentRecord"]]
        plan = remote.plan(*self.args)
        self.assertTrue(plan["createParentRecord"])
        self.columns.append(dict(id="fldNew", name=remote.UI["fields"]["parentRecord"],
                                 type="link", link_table="tblOne",
                                 bidirectional=False, multiple=False))
        with self.assertRaisesRegex(ValueError, "changed"):
            remote.apply(*self.args, plan)
        self.assertEqual(self.creates, [])
        self.assertFalse(self.writes)

    def test_interrupted_parent_creation_reuses_verified_column_on_next_preview(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.columns = [column for column in self.columns
                        if column["name"] != remote.UI["fields"]["parentRecord"]]
        plan = remote.plan(*self.args)
        self.assertTrue(plan["createParentRecord"])
        self.columns.append(dict(id="fldCreated", **remote.PARENT_RECORD, link_table="tblOne"))
        again = remote.plan(*self.args)
        self.assertFalse(again["createParentRecord"])
        self.assertFalse(again["changed"])
        self.assertIn("Map issueTracker.fields.parentRecord", again["actions"])
        remote.apply(*self.args, again)
        self.assertEqual(self.config["issueTracker"]["fields"]["parentRecord"], "fldCreated")
        self.assertFalse(self.creates or self.writes)

    def test_parent_creation_readback_failures_do_not_save_mapping_or_retry(self):
        def run(readback):
            self.setUp()
            self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
            self.columns = [column for column in self.columns
                            if column["name"] != remote.UI["fields"]["parentRecord"]]
            plan = remote.plan(*self.args)

            def mutate(command, **kwargs):
                reply = self.bot(command, **kwargs)
                if "+field-create" in command:
                    readback()
                return reply

            self.run_bot.side_effect = mutate
            with self.assertRaises(ValueError):
                remote.apply(*self.args, plan)
            self.assertNotIn("parentRecord", self.config["issueTracker"]["fields"])
            self.assertEqual(len(self.creates), 1)
            self.assertFalse(self.writes)
            self.assertEqual(self.path.read_bytes(), self.original)

        run(lambda: self.columns[-1].update(multiple=True))
        run(lambda: self.columns[-1].update(bidirectional=True))
        run(lambda: self.columns[-1].update(link_table="tblOther"))
        run(lambda: self.columns[-1].update(type="text"))
        run(lambda: self.columns[-1].update(table_id="tblOther"))
        run(lambda: self.columns[-1].update(tableId="tblOther"))
        run(lambda: self.columns[-1].update(table_id="tblOne", tableId="tblOther"))
        run(lambda: self.columns[-1].update(name=" "))
        run(lambda: self.columns[-1].update(multiple=0))
        run(lambda: self.columns[-1].update(bidirectional="false"))
        run(lambda: self.columns.pop())
        run(lambda: self.columns.append(
            dict(id="fldDup", name=remote.UI["fields"]["parentRecord"], type="link",
                 link_table="tblOne", bidirectional=False, multiple=False)))

    def test_configured_parent_record_takes_priority_over_unmapped_custom_link(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.columns = [column for column in self.columns
                        if column["name"] != remote.UI["fields"]["parentRecord"]]
        self.columns.append(dict(id="fldParent", name="Parent relation", type="link",
                                 link_table="tblOne", bidirectional=False, multiple=False))
        self.columns.append(dict(id="fldCustom", name="Other link", type="link",
                                 link_table="tblOne", bidirectional=False, multiple=False))
        self.config["issueTracker"]["fields"]["parentRecord"] = "fldParent"
        before = deepcopy(self.columns)
        plan = remote.plan(*self.args)
        self.assertFalse(plan["changed"])
        self.assertFalse(plan["createParentRecord"])
        self.assertEqual(self.config["issueTracker"]["fields"]["parentRecord"], "fldParent")
        self.assertEqual(self.columns, before)
        self.assertFalse(self.creates or self.writes)

    def test_standard_parent_with_unmapped_custom_link_stops_preview(self):
        for names in (["Supervisor"], ["Supervisor", "Department"]):
            self.setUp()
            self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
            for index, name in enumerate(names):
                self.columns.append(dict(id=f"fldCustom{index}", name=name, type="link",
                                         link_table="tblOne", bidirectional=False,
                                         multiple=False))
            before = deepcopy(self.columns)
            with self.subTest(names=names):
                with self.assertRaisesRegex(
                        ValueError, "configure.*issueTracker.fields.parentRecord"):
                    remote.plan(*self.args)
                self.assertNotIn("parentRecord", self.config["issueTracker"]["fields"])
                self.assertEqual(self.columns, before)
                self.assertFalse(self.creates or self.writes)

    def test_unmapped_custom_self_link_stops_preview_for_manual_configuration(self):
        for names in (["Supervisor"], ["Supervisor", "Department"]):
            self.setUp()
            self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
            self.columns = [column for column in self.columns
                            if column["name"] != remote.UI["fields"]["parentRecord"]]
            for index, name in enumerate(names):
                self.columns.append(dict(id=f"fldCustom{index}", name=name, type="link",
                                         link_table="tblOne", bidirectional=False,
                                         multiple=False))
            before = deepcopy(self.columns)
            with self.subTest(names=names):
                with self.assertRaisesRegex(
                        ValueError, "configure.*issueTracker.fields.parentRecord"):
                    remote.plan(*self.args)
                self.assertNotIn("parentRecord", self.config["issueTracker"]["fields"])
                self.assertEqual(self.columns, before)
                self.assertFalse(self.creates or self.writes)

    def test_unmapped_custom_self_link_conflicting_table_ownership_is_rejected(self):
        for metadata in (dict(table_id="tblOther"), dict(tableId="tblOther"),
                         dict(table_id="tblOne", tableId="tblOther")):
            self.setUp()
            self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
            self.columns = [column for column in self.columns
                            if column["name"] != remote.UI["fields"]["parentRecord"]]
            self.columns.append(dict(id="fldCustom", name="Supervisor", type="link",
                                     link_table="tblOne", bidirectional=False,
                                     multiple=False, **metadata))
            with self.subTest(metadata=metadata):
                with self.assertRaisesRegex(ValueError, "table metadata|another table"):
                    remote.plan(*self.args)
                self.assertNotIn("parentRecord", self.config["issueTracker"]["fields"])
                self.assertFalse(self.creates or self.writes)

    def test_non_candidate_custom_links_do_not_block_creation(self):
        cases = [
            dict(name=remote.UI["fields"]["dependencies"], type="link",
                 link_table="tblOne", bidirectional=False, multiple=False),
            dict(name="External link", type="link", link_table="tblOther",
                 bidirectional=False, multiple=False),
            dict(name="Bidirectional link", type="link", link_table="tblOne",
                 bidirectional=True, multiple=False),
            dict(name="Multi-value link", type="link", link_table="tblOne",
                 bidirectional=False, multiple=True),
            dict(name="Primary link", type="link", link_table="tblOne",
                 bidirectional=False, multiple=False, is_primary=True),
            dict(name="Non-link", type="text"),
            dict(name="False-flag link", type="link", link_table="tblOne",
                 bidirectional=0, multiple=False),
        ]
        for index, attributes in enumerate(cases):
            self.setUp()
            self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
            self.columns = [column for column in self.columns
                            if column["name"] != remote.UI["fields"]["parentRecord"]]
            self.columns.append(dict(id="fldCustom", **attributes))
            with self.subTest(index=index):
                plan = remote.plan(*self.args)
                self.assertTrue(plan["createParentRecord"])
                self.assertFalse(self.creates or self.writes)
        self.setUp()
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.columns = [column for column in self.columns
                        if column["name"] != remote.UI["fields"]["parentRecord"]]
        self.columns.append(dict(id="fldMapped", name="Custom relation", type="link",
                                 link_table="tblOne", bidirectional=False, multiple=False))
        self.config["issueTracker"]["fields"]["dependencies"] = "fldMapped"
        plan = remote.plan(*self.args)
        self.assertTrue(plan["createParentRecord"])
        self.assertFalse(self.creates or self.writes)

    def test_parent_record_requires_false_none_or_missing_for_flags(self):
        for key in ("multiple", "bidirectional"):
            for value in (0, "", "false", "0", [], 1, True):
                self.setUp()
                self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
                self.columns[1][key] = value
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    remote.plan(*self.args)
                self.assertFalse(self.creates or self.writes)
            for value in (False, None):
                self.setUp()
                self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
                self.columns[1][key] = value
                with self.subTest(key=key, value=value):
                    plan = remote.plan(*self.args)
                    self.assertFalse(plan["changed"])
                    self.assertEqual(self.config["issueTracker"]["fields"]["parentRecord"],
                                     "fldParent")
            self.setUp()
            self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
            self.columns[1].pop(key)
            with self.subTest(key=key, missing=True):
                plan = remote.plan(*self.args)
                self.assertFalse(plan["changed"])

    def test_configured_parent_record_table_ownership_must_not_conflict(self):
        self.field["options"].append({"name": remote.STATES["awaiting_merge"]})
        self.columns[1] = dict(id="fldParent", name="Parent relation", type="link",
                               link_table="tblOne", bidirectional=False, multiple=False,
                               table_id="tblOne", tableId="tblOne")
        self.config["issueTracker"]["fields"]["parentRecord"] = "fldParent"
        plan = remote.plan(*self.args)
        self.assertFalse(plan["changed"])
        for key in ("table_id", "tableId"):
            self.columns[1][key] = "tblOther"
            with self.subTest(key=key), self.assertRaisesRegex(
                    ValueError, "table metadata|another table"):
                remote.plan(*self.args)
            self.columns[1][key] = "tblOne"
        self.assertFalse(self.creates or self.writes)

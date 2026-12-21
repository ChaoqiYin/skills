"""Offline checks for in-place status field upgrades."""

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
        self.config = {"issueTracker": dict(provider="lark-base", identity="bot",
                                           baseToken="base", tableId="tblOne",
                                           fields=dict(status="fldOne"), states=self.states)}
        self.args = (self.project, self.config, self.original)
        options = [{"name": "Extra", "color": 1, "id": "optExtra"},
                   {"name": "Custom", "id": "optCustom", "color": 3}]
        options.extend({"name": value} for key, value in self.states.items() if key != "ready")
        self.field = dict(id="fldOne", name="Workflow", type="select", options=options,
                          multiple=False, description="Keep this")
        self.writes = []
        mock = patch.object(remote.subprocess, "run", side_effect=self.bot)
        self.run_bot = mock.start()
        self.addCleanup(mock.stop)

    def bot(self, command, **kwargs):
        self.assertEqual(command[2], str(remote.BOT))
        config = Path(command[command.index("--project") + 1]) / ".bottack/config.json"
        self.assertNotEqual(config, self.path)
        raw = config.read_bytes()
        self.assertEqual(hashlib.sha256(raw).hexdigest(), command[command.index("--config-sha256") + 1])
        self.settings = json.loads(raw)
        self.assertEqual(self.settings["issueTracker"]["identity"], "bot")
        op = command[command.index("base") + 1]
        if op == "+field-get":
            data = {"field": self.field}
        else:
            self.assertEqual(op, "+field-update")
            self.assertIn("--yes", command)
            self.assertEqual(command[command.index("--field-id") + 1], "fldOne")
            target = json.loads(command[command.index("--json") + 1])
            self.writes.append(target)
            self.field.update(target)
            self.field["options"][-1]["id"] = "optNew"
            data = {}
        return subprocess.CompletedProcess(command, 0, json.dumps(dict(ok=True, identity="bot", data=data)))

    def test_preview_then_append_once_preserves_options_and_custom_mapping(self):
        before = deepcopy(self.field)
        plan = remote.plan(*self.args)
        self.assertTrue(plan["changed"])
        self.assertFalse(self.writes)
        self.assertNotIn("app", self.settings["issueTracker"])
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

    def test_unknown_write_result_is_never_retried(self):
        plan = remote.plan(*self.args)
        self.run_bot.side_effect = lambda cmd, **kw: (
            subprocess.CompletedProcess(cmd, 1, b"") if "+field-update" in cmd else self.bot(cmd, **kw))
        with self.assertRaisesRegex(ValueError, "failed"):
            remote.apply(*self.args, plan)
        self.assertEqual(sum("+field-update" in c.args[0] for c in self.run_bot.call_args_list), 1)

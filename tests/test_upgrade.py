import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest
from unittest.mock import patch


PLUGIN = Path(__file__).resolve().parents[1] / "plugins/bottack"
SCRIPT = PLUGIN / "skills/setup-bot/scripts/upgrade.py"
SPEC = importlib.util.spec_from_file_location("upgrade", SCRIPT)
upgrade = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(upgrade)
SCHEMA = PLUGIN / "skills/setup-bot/assets/config.schema.json"
HAS_PARENT_SCHEMA = "parentRecord" in json.loads(SCHEMA.read_bytes())["properties"][
    "issueTracker"]["properties"]["fields"]["properties"]


class UpgradeTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.project = Path(folder.name)
        self.path = self.project / ".bottack/config.json"
        self.path.parent.mkdir()
        self.config = json.loads((PLUGIN / "config.json").read_bytes())
        self.tracker = self.config["issueTracker"]

    def write(self, path=None):
        original = json.dumps(self.config, indent=4).encode() + b"\n"
        (path or self.path).write_bytes(original)
        return original

    def cli(self, *args, code=0):
        result = subprocess.run([sys.executable, "-B", SCRIPT, "--project", self.project, *args],
                                capture_output=True, text=True)
        self.assertEqual(result.returncode, code, result.stderr)
        return json.loads(result.stderr if code else result.stdout)

    def test_preview_only_then_backup_preserve_and_repeat(self):
        self.config["roles"]["candidates"] = ["claude", "claude", "codex"]
        self.config["repository"] = {"authorization": dict(
            merge=True, commit=True, push=False, createPullRequest=True, updatePullRequest=False,
            closePullRequest=True, deleteBranch=True, forcePush=False, pushProtectedBranch=False, deploy=False)}
        self.tracker["authorization"] = dict(source="private information", scope="assigned", stopConditions=None,
                                             execute=True, updateRecords=True, comment=False, mention=True)
        self.tracker["decisionMakers"] = [dict(personId="person", decisions=["review"], source="owner")]
        self.tracker["acceptanceRule"] = "Manual review"
        del self.tracker["states"]["awaiting_merge"]
        original = self.write()
        preview = self.cli()
        self.assertTrue(preview["changed"])
        self.assertNotIn("private information", json.dumps(preview))
        actions = " ".join(preview["actions"])
        self.assertIn("Remove repository.authorization", actions)
        self.assertIn("Remove issueTracker.authorization", actions)
        self.assertIn("issueTracker.decisionMakers", actions)
        self.assertIn("issueTracker.acceptanceRule", actions)
        self.assertNotIn("Manual review", json.dumps(preview))
        self.assertIn("stopConditions", actions)
        self.assertIn("approve merges", actions)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertEqual(list(self.path.parent.iterdir()), [self.path])
        result = self.cli("--apply", preview["digest"])
        backup = Path(result["backup"])
        self.assertEqual(backup.read_bytes(), original)
        self.assertEqual(backup.stat().st_mode & 0o777, 0o600)
        del self.config["repository"], self.tracker["authorization"]
        del self.tracker["decisionMakers"], self.tracker["acceptanceRule"]
        self.tracker["states"]["awaiting_merge"] = None
        self.assertEqual(json.loads(self.path.read_bytes()), self.config)
        current = self.cli()
        self.assertFalse(current["changed"])
        self.assertIsNone(self.cli("--apply", current["digest"])["backup"])
        self.assertEqual(len(list(self.path.parent.glob("*.bak"))), 1)

    def test_minimal_models_file_is_retained_and_current_file_wins(self):
        self.config = {key: self.config[key] for key in ("version", "roles", "tools")}
        legacy = self.path.with_name("models.json")
        original = self.write(legacy)
        preview = upgrade.upgrade(self.project)
        self.assertFalse(self.path.exists())
        upgrade.upgrade(self.project, preview["digest"])
        self.assertEqual(legacy.read_bytes(), original)
        self.assertEqual(json.loads(self.path.read_bytes()), self.config)
        legacy.write_text("obsolete")
        self.assertFalse(upgrade.upgrade(self.project)["changed"])

    def test_upgrade_preserves_project_instructions_without_dispatch(self):
        self.config["repository"] = {"authorization": {"merge": False}}
        self.write()
        instructions = self.project / "AGENTS.md"
        original = b"Keep project-specific rules intact.\n"
        instructions.write_bytes(original)
        with patch.object(subprocess, "Popen", side_effect=AssertionError("unexpected process")):
            preview = upgrade.upgrade(self.project)
            self.assertTrue(preview["changed"])
            upgrade.upgrade(self.project, preview["digest"])
            self.assertFalse(upgrade.upgrade(self.project)["changed"])
        self.assertEqual(instructions.read_bytes(), original)
        self.assertFalse((self.project / "CLAUDE.md").exists())

    def test_mixed_shapes_without_version_detection(self):
        del self.config["envFile"]
        self.tracker["app"].update(envFile="credentials.local", appIdEnv="CUSTOM_ID")
        self.tracker["fields"].update(recordings="field-id", progress=None)
        self.write()
        upgrade.upgrade(self.project, upgrade.upgrade(self.project)["digest"])
        result = json.loads(self.path.read_bytes())
        self.assertEqual(result["envFile"], "credentials.local")
        self.assertEqual(result["issueTracker"]["app"],
                         dict(appIdEnv="${CUSTOM_ID}", appSecretEnv="${FEISHU_APP_SECRET}"))
        fields = result["issueTracker"]["fields"]
        self.assertEqual(fields["attachments"], "field-id")
        self.assertNotIn("recordings", fields)
        self.assertNotIn("progress", fields)

    def test_preserves_legacy_parent_record_mapping_when_null_or_field_id(self):
        if not HAS_PARENT_SCHEMA:
            self.skipTest("Frozen parentRecord config schema is required to save a valid mapping")
        for value in (None, "fldParent"):
            with self.subTest(value=value):
                self.setUp()
                self.tracker["fields"]["parentRecord"] = value
                self.config["repository"] = {"authorization": {"merge": False}}
                original = self.write()
                preview = upgrade.upgrade(self.project)
                self.assertTrue(preview["changed"])
                self.assertNotIn("parentRecord", " ".join(preview["actions"]))
                self.assertEqual(self.path.read_bytes(), original)
                result = upgrade.upgrade(self.project, preview["digest"])
                self.assertEqual(Path(result["backup"]).read_bytes(), original)
                fields = json.loads(self.path.read_bytes())["issueTracker"]["fields"]
                self.assertEqual(fields["parentRecord"], value)
                self.assertNotIn("repository", json.loads(self.path.read_bytes()))
                self.assertFalse(upgrade.upgrade(self.project)["changed"])

    def test_invalid_parent_record_value_blocks_before_remote_or_local_write(self):
        for value in ({"field": "fldParent"}, 1, "", "bad id!"):
            with self.subTest(value=value):
                self.setUp()
                self.tracker["fields"]["parentRecord"] = value
                original = self.write()
                with self.assertRaises(ValueError):
                    upgrade.upgrade(self.project)
                self.assertEqual(self.path.read_bytes(), original)
                self.assertFalse(list(self.path.parent.glob("*.bak")))

    def test_migrate_keeps_parent_record_mapping(self):
        for value in (None, "fldParent"):
            with self.subTest(value=value):
                config = json.loads(json.dumps(self.config))
                config["issueTracker"]["fields"]["parentRecord"] = value
                actions = upgrade.migrate(config)
                self.assertEqual(config["issueTracker"]["fields"]["parentRecord"], value)
                self.assertNotIn("parentRecord", " ".join(actions))

    def test_unknown_and_conflicting_data_remain_untouched(self):
        for changes in ({"version": 99}, {"custom": "original"},
                        {"repository": {"authorization": {"push": True}, "custom": "keep"}},
                        {"repository": {"authorization": {"custom": True}}},
                        {"issueTracker": {"authorization": {"custom": False}}},
                        {"issueTracker": {"authorization": {"source": {"custom": "keep"}}}},
                        {"issueTracker": {"authorization": None}},
                        {"issueTracker": {"decisionMakers": [dict(personId="id", decisions=["review"],
                                                                  source="owner", custom=True)]}},
                        {"issueTracker": {"acceptanceRule": {"custom": "keep"}}},
                        {"repository": {"authorization": {"merge": 0}}},
                        {"issueTracker": {"fields": {"attachments": "first", "recordings": "second"}}},
                        {"issueTracker": {"fields": {"progress": "mapped"}}},
                        {"issueTracker": {"app": {"envFile": "different"}}},
                        {"issueTracker": {"app": {"envFile": None}}}):
            with self.subTest(changes=changes):
                config = json.loads(json.dumps(self.config))
                upgrade.manager.merge(config, changes)
                original = json.dumps(config).encode()
                self.path.write_bytes(original)
                with self.assertRaises(ValueError):
                    upgrade.upgrade(self.project)
                self.assertEqual(self.path.read_bytes(), original)

    def test_digest_binds_source_bytes_and_project(self):
        self.config["repository"] = {"authorization": {"merge": False}}
        raw = self.write()
        digest = upgrade.upgrade(self.project)["digest"]
        self.path.write_bytes(raw + b" ")
        with self.assertRaisesRegex(ValueError, "Preview mismatch"):
            upgrade.upgrade(self.project, digest)
        other = self.project / "other"
        (other / ".bottack").mkdir(parents=True)
        (other / ".bottack/config.json").write_bytes(raw)
        with self.assertRaisesRegex(ValueError, "Preview mismatch"):
            upgrade.upgrade(other, digest)
        self.assertFalse(list(self.project.rglob("*.bak")))

    def test_existing_app_without_env_file_uses_template_path(self):
        self.config.pop("envFile")
        self.tracker.update(provider="lark-base", baseToken="base", tableId="table",
                            viewId="view", url="https://example.org")
        self.tracker["fields"] = {key: f"fld{position}"
                                  for position, key in enumerate(self.tracker["fields"])}
        self.tracker["states"] = {key: key for key in self.tracker["states"]}
        original = self.write()
        seen = {}

        def plan(project, config, raw):
            seen["envFile"] = config["envFile"]
            seen["app"] = config["issueTracker"]["app"]
            return dict(changed=False, digest="d", actions=[])

        with patch.object(upgrade, "sibling") as load:
            load.return_value.plan.side_effect = plan
            preview = upgrade.upgrade(self.project)
            self.assertTrue(preview["changed"])
            self.assertIn("Set envFile to the project template path", preview["actions"])
            self.assertEqual(self.path.read_bytes(), original)
            result = upgrade.upgrade(self.project, preview["digest"])
            self.assertIsNotNone(result["backup"])
            self.assertEqual(json.loads(self.path.read_bytes())["envFile"],
                             upgrade.DEFAULTS["envFile"])
            self.assertFalse(upgrade.upgrade(self.project)["changed"])
        self.assertEqual(seen["envFile"], upgrade.DEFAULTS["envFile"])
        self.assertEqual(seen["app"], self.tracker["app"])

    def test_env_file_default_requires_existing_app_and_explicit_value(self):
        config = json.loads(json.dumps(self.config))
        config["issueTracker"]["provider"] = "lark-base"
        config.pop("envFile")
        upgrade.migrate(config)
        self.assertEqual(config["envFile"], upgrade.DEFAULTS["envFile"])
        for change in (lambda c: c["issueTracker"].pop("app"),
                       lambda c: c.update(envFile=None)):
            with self.subTest(change=change):
                config = json.loads(json.dumps(self.config))
                config["issueTracker"]["provider"] = "lark-base"
                config.pop("envFile")
                change(config)
                upgrade.migrate(config)
                with self.assertRaises(ValueError):
                    upgrade.manager.validate_config(self.path, config)

    def test_missing_or_invalid_credentials_block_before_remote_or_write(self):
        cases = [
            lambda c: c["issueTracker"].pop("app"),
            lambda c: c.update(envFile=None),
            lambda c: c["issueTracker"].update(app=None),
            lambda c: c["issueTracker"]["app"].update(appSecretEnv="${FEISHU_APP_ID}"),
            lambda c: c["issueTracker"]["app"].update(appSecretEnv="bad-name"),
            lambda c: c.update(envFile="${BAD}"),
        ]
        for index, change in enumerate(cases):
            with self.subTest(index=index):
                self.setUp()
                tracker = self.tracker
                tracker.update(provider="lark-base", baseToken="base", tableId="table",
                               viewId="view", url="https://example.org")
                tracker["fields"] = {key: f"fld{position}"
                                     for position, key in enumerate(tracker["fields"])}
                tracker["states"] = {key: key for key in tracker["states"]}
                change(self.config)
                original = self.write()
                mapping = json.loads(original)["issueTracker"]
                with patch.object(upgrade, "sibling") as load, \
                        patch.object(subprocess, "Popen",
                                     side_effect=AssertionError("unexpected process")):
                    with self.assertRaisesRegex(ValueError, "app|envFile|credential|required"):
                        upgrade.upgrade(self.project)
                    load.assert_not_called()
                self.assertEqual(self.path.read_bytes(), original)
                self.assertEqual(json.loads(self.path.read_bytes())["issueTracker"], mapping)
                self.assertEqual(list(self.path.parent.iterdir()), [self.path])

    def test_remote_retry_after_interruption_and_concurrent_change(self):
        self.tracker["authorization"] = {"execute": False}
        self.tracker.update(provider="lark-base", baseToken="base", tableId="table",
                            viewId="view", url="https://example.org")
        self.tracker["fields"] = {k: k for k in self.tracker["fields"]}
        self.tracker["states"] = {k: k for k in self.tracker["states"] if k != "awaiting_merge"}
        raw = self.write()
        pending = True

        def plan(project, config, original):
            tracker = config["issueTracker"]
            self.assertEqual(tracker["app"], self.tracker["app"])
            self.assertNotIn("authorization", tracker)
            tracker["states"]["awaiting_merge"] = "mapped"
            return dict(changed=pending, digest=str(pending), actions=["map"])

        with patch.object(upgrade, "sibling") as load:
            remote = load.return_value
            remote.plan.side_effect = plan
            digest = upgrade.upgrade(self.project)["digest"]
            remote.apply.side_effect = ValueError("write uncertain")
            with self.assertRaisesRegex(ValueError, "Backup: .*write uncertain"):
                upgrade.upgrade(self.project, digest)
            self.assertEqual(self.path.read_bytes(), raw)
            pending = False
            with self.assertRaisesRegex(ValueError, "Preview mismatch"):
                upgrade.upgrade(self.project, digest)
            fresh = upgrade.upgrade(self.project)
            self.assertTrue(fresh["changed"])
            upgrade.upgrade(self.project, fresh["digest"])
            remote.apply.assert_called_once()
            self.assertFalse(upgrade.upgrade(self.project)["changed"])
            self.assertEqual(json.loads(self.path.read_bytes())["issueTracker"]["app"],
                             self.tracker["app"])

    def test_race_before_save_does_not_overwrite_other_writers(self):
        self.config["repository"] = {"authorization": {"merge": False}}
        original = self.write()
        digest = upgrade.upgrade(self.project)["digest"]
        save = upgrade.manager.save_config

        def concurrent_save(*args, **kwargs):
            self.path.write_bytes(original + b" ")
            save(*args, **kwargs)

        with patch.object(upgrade.manager, "save_config", side_effect=concurrent_save):
            with self.assertRaisesRegex(ValueError, "changed before save"):
                upgrade.upgrade(self.project, digest)
        self.assertEqual(self.path.read_bytes(), original + b" ")
        self.assertFalse((self.path.parent / "upgrade.lock").exists())

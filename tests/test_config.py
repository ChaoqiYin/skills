import importlib.util
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


PLUGIN = Path(__file__).resolve().parents[1] / "plugins/bottack"
SCRIPT = PLUGIN / "skills/setup-bot/scripts/config.py"
SPEC = importlib.util.spec_from_file_location("project_config", SCRIPT)
manager = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(manager)


class ProjectConfigTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.project = Path(folder.name)
        self.path = self.project / ".bottack/config.json"
        self.template = json.loads((PLUGIN / "config.json").read_bytes())

    def cli(self, *args, data=None, code=0):
        result = subprocess.run([sys.executable, "-B", SCRIPT, self.path, *args],
                                input=json.dumps(data), text=True, capture_output=True)
        self.assertEqual(result.returncode, code, result.stderr)
        if not code:
            self.assertIs(json.loads(result.stdout)["ok"], True)

    def test_initialize_idempotent_and_update_one_section(self):
        self.cli("init", data=self.template)
        first = self.path.stat().st_ino
        self.cli("init", data=self.template)
        self.assertEqual(first, self.path.stat().st_ino)
        self.cli("check")
        self.cli("update", "--section", "roles", data={"review": "claude"})
        self.cli("init", data=self.template, code=2)
        self.template["roles"]["review"] = "claude"
        self.assertEqual(json.loads(self.path.read_bytes()), self.template)

    def test_retired_settings_cannot_be_reintroduced(self):
        self.assertNotIn("repository", self.template)
        self.assertNotIn("authorization", self.template["issueTracker"])
        self.cli("init", data=self.template)
        original = self.path.read_bytes()
        self.cli("check", "--section", "repository", code=2)
        self.cli("update", "--section", "repository", data={}, code=2)
        self.cli("update", "--section", "issueTracker", data={"authorization": {}}, code=2)
        self.cli("update", data={"repository": {}}, code=2)
        self.assertEqual(self.path.read_bytes(), original)

    def test_partial_tracker_does_not_block_role_changes(self):
        self.template["issueTracker"]["provider"] = "lark-base"
        self.cli("init", data=self.template)
        self.cli("check", code=2)
        self.cli("update", "--section", "roles", data={"candidates": ["codex", "codex"]})
        self.cli("check", "--section", "roles")
        original = self.path.read_bytes()
        self.cli("update", "--section", "issueTracker", data={"app": None}, code=2)
        self.assertEqual(self.path.read_bytes(), original)
        self.assertIn("app", json.loads(self.path.read_bytes())["issueTracker"])

    def test_enabled_tracker_requires_app_and_env_file(self):
        self.template["issueTracker"].update(provider="lark-base")
        manager.validate_config(self.path, self.template)
        cases = [
            lambda c: c["issueTracker"].pop("app"),
            lambda c: c["issueTracker"].update(app=None),
            lambda c: c["issueTracker"]["app"].pop("appSecretEnv"),
            lambda c: c["issueTracker"]["app"].update(appSecretEnv="${FEISHU_APP_ID}"),
            lambda c: c["issueTracker"]["app"].update(appSecretEnv="literal"),
            lambda c: c.pop("envFile"),
            lambda c: c.update(envFile=None),
            lambda c: c.update(envFile=" "),
            lambda c: c.update(envFile="${ENV_FILE}"),
        ]
        for index, change in enumerate(cases):
            with self.subTest(index=index):
                config = json.loads(json.dumps(self.template))
                config["issueTracker"]["app"] = {
                    "appIdEnv": "${FEISHU_APP_ID}",
                    "appSecretEnv": "${FEISHU_APP_SECRET}",
                }
                config["envFile"] = ".bottack/.env"
                change(config)
                with self.assertRaises(ValueError):
                    manager.validate_config(self.path, config, complete=True)

    def test_disabled_tracker_does_not_require_credentials(self):
        config = json.loads(json.dumps(self.template))
        config.pop("envFile")
        config["issueTracker"].pop("app")
        config["issueTracker"]["provider"] = "none"
        manager.validate_config(self.path, config, complete=True)
        self.cli("init", data=config)
        self.cli("check")

    def test_migration_adds_credentials_without_clearing_mappings(self):
        tracker = self.template["issueTracker"]
        tracker.pop("app")
        self.template.pop("envFile")
        tracker.update(provider="lark-base", baseToken="base", tableId="table", viewId="view",
                       url="https://example.com")
        tracker["fields"] = {key: f"fld{index}"
                             for index, key in enumerate(tracker["fields"])}
        tracker["states"] = {key: key for key in tracker["states"]}
        self.path.parent.mkdir()
        self.path.write_bytes(json.dumps(self.template).encode())
        original = json.loads(self.path.read_bytes())
        self.cli("check", code=2)
        app = {"appIdEnv": "${FEISHU_APP_ID}", "appSecretEnv": "${FEISHU_APP_SECRET}"}
        self.cli("update", data={"envFile": ".bottack/.env",
                                 "issueTracker": {"app": app}})
        saved = json.loads(self.path.read_bytes())
        self.assertEqual(saved["envFile"], ".bottack/.env")
        self.assertEqual(saved["issueTracker"]["app"], app)
        for key in ("baseToken", "tableId", "viewId", "url", "fields", "states"):
            self.assertEqual(saved["issueTracker"][key], original["issueTracker"][key])
        self.cli("check")

    def test_complete_tracker_and_switch_target(self):
        tracker = self.template["issueTracker"]
        tracker.update(provider="lark-base", baseToken="base", tableId="table", viewId="view",
                       url="https://example.com")
        for key in ("fields", "states"):
            tracker[key] = {k: k for k in tracker[key]}
        self.cli("init", data=self.template)
        self.cli("check")
        self.cli("update", data={"issueTracker": {"tableId": "next", "authorization": {"execute": True}}}, code=2)
        self.cli("update", "--section", "issueTracker", data={"tableId": "next"})
        changed = json.loads(self.path.read_bytes())["issueTracker"]
        self.assertEqual(changed["baseToken"], "base")
        self.assertEqual(changed["tableId"], "next")
        self.assertNotIn("authorization", changed)
        for key in ("viewId", "url"):
            self.assertFalse(changed[key])
        for key in ("fields", "states"):
            self.assertFalse(any(changed[key].values()))
        self.cli("update", data={"issueTracker": {"baseToken": "new"}})
        self.assertIsNone(json.loads(self.path.read_bytes())["issueTracker"]["tableId"])

    def test_complete_tracker_without_view_id_passes(self):
        tracker = self.template["issueTracker"]
        tracker.update(provider="lark-base", baseToken="base", tableId="table",
                       url="https://example.com")
        for key in ("fields", "states"):
            tracker[key] = {k: k for k in tracker[key]}
        for value in ("absent", None, "view"):
            with self.subTest(viewId=value):
                if value == "absent":
                    tracker.pop("viewId", None)
                else:
                    tracker["viewId"] = value
                manager.validate_config(self.path, self.template, complete=True)
        tracker["viewId"] = None
        self.cli("init", data=self.template)
        self.cli("check")

    def test_reject_invalid_shapes_and_references(self):
        for patch in ({"roles": {"review": "unknown"}}, {"roles": {"candidates": ["codex"]}},
                      {"tools": {"codex": {"command": [" "]}}}, {"tools": {"claude": None}},
                      {"issueTracker": {"authorization": {"execute": True}}},
                      {"issueTracker": {"decisionMakers": []}},
                      {"issueTracker": {"acceptanceRule": None}},
                      {"repository": {"authorization": {"deploy": True}}},
                      {"issueTracker": {"provider": "lark-base", "identity": "user"}},
                      {"issueTracker": {"handoffDirectory": "../outside"}},
                      {"issueTracker": {"app": {"appSecretEnv": "literal"}}},
                      {"issueTracker": {"provider": "lark-base", "app": {"appSecretEnv": "${FEISHU_APP_ID}"}}},
                      {"envFile": "${BAD}", "issueTracker": {"provider": "lark-base"}},
                      {"unknown": None}, {"version": True}):
            with self.subTest(patch=patch), self.assertRaises(ValueError):
                config = json.loads(json.dumps(self.template))
                manager.merge(config, patch)
                manager.validate_config(self.path, config)
        del self.template["tools"]["codex"]
        with self.assertRaisesRegex(ValueError, "undefined tool"):
            manager.validate_config(self.path, self.template, "roles")

    def test_user_attachment_mapping_is_optional_and_distinct_from_delivery(self):
        tracker = self.template["issueTracker"]
        tracker.update(provider="lark-base", baseToken="base", tableId="table", viewId="view",
                       url="https://example.com")
        for key in ("fields", "states"):
            tracker[key] = {k: k for k in tracker[key]}
        tracker["fields"].pop("userAttachments")
        manager.validate_config(self.path, self.template, complete=True)
        tracker["fields"]["userAttachments"] = None
        manager.validate_config(self.path, self.template, complete=True)
        tracker["fields"]["userAttachments"] = tracker["fields"]["attachments"]
        with self.assertRaisesRegex(ValueError, "userAttachments"):
            manager.validate_config(self.path, self.template, complete=True)

    def test_parent_record_mapping_is_restored_and_optional_in_complete_check(self):
        fields = self.template["issueTracker"]["fields"]
        self.assertIsNone(fields["parentRecord"])
        schema = json.loads((PLUGIN / "skills/setup-bot/assets/config.schema.json").read_bytes())
        self.assertIn(
            "parentRecord",
            schema["properties"]["issueTracker"]["properties"]["fields"]["properties"])
        tracker = self.template["issueTracker"]
        tracker.update(provider="lark-base", baseToken="base", tableId="table", viewId="view",
                       url="https://example.com")
        for key in ("fields", "states"):
            tracker[key] = {k: k for k in tracker[key]}
        manager.validate_config(self.path, self.template, complete=True)
        tracker["fields"]["parentRecord"] = None
        manager.validate_config(self.path, self.template, complete=True)
        tracker["fields"].pop("parentRecord")
        manager.validate_config(self.path, self.template, complete=True)
        tracker["fields"]["parentRecord"] = "fldParent"
        manager.validate_config(self.path, self.template, complete=True)

    def test_parent_record_mapping_rejects_invalid_values_and_duplicates(self):
        tracker = self.template["issueTracker"]
        tracker.update(provider="lark-base", baseToken="base", tableId="table", viewId="view",
                       url="https://example.com")
        for key in ("fields", "states"):
            tracker[key] = {k: k for k in tracker[key]}
        for value in ("", " ", "bad id", "fldParent!", 123, {}, []):
            with self.subTest(value=value):
                config = json.loads(json.dumps(self.template))
                config["issueTracker"]["fields"]["parentRecord"] = value
                with self.assertRaisesRegex(ValueError, "parentRecord|invalid"):
                    manager.validate_config(self.path, config, complete=True)
        for other in ("title", "dependencies", "attachments"):
            with self.subTest(other=other):
                config = json.loads(json.dumps(self.template))
                config["issueTracker"]["fields"]["parentRecord"] = \
                    config["issueTracker"]["fields"][other]
                with self.assertRaisesRegex(ValueError, "duplicate mapping"):
                    manager.validate_config(self.path, config, complete=True)
        config = json.loads(json.dumps(self.template))
        config["issueTracker"]["fields"]["parentRecord"] = "bad id"
        self.path.parent.mkdir()
        self.path.write_bytes(json.dumps(config).encode())
        original = self.path.read_bytes()
        self.cli("check", code=2)
        self.cli("update", "--section", "issueTracker",
                 data={"fields": {"parentRecord": "bad id"}}, code=2)
        self.assertEqual(self.path.read_bytes(), original)

    def test_skill_path_and_metadata(self):
        check = manager.validate_config
        skill = self.project / "SKILL.md"
        self.template["verification"]["skillPath"] = "SKILL.md"
        for invalid in (None, "No metadata", "---\nname: verify\n---\n"):
            if invalid:
                skill.write_text(invalid)
            with self.assertRaises(ValueError):
                check(self.path, self.template)
        skill.write_text("---\nname: verify\ndescription: Test workflow\n---\n")
        check(self.path, self.template)
        self.template["verification"]["skillPath"] = str(skill.absolute())
        with self.assertRaises(ValueError):
            check(self.path, self.template)

    def test_explicit_repair_keeps_boolean_types(self):
        config = self.template
        config["version"] = True
        self.path.parent.mkdir()
        self.path.write_text(json.dumps(config))
        self.cli("update", data={"version": 1})
        self.assertIs(type(json.loads(self.path.read_bytes())["version"]), int)

    def test_stale_snapshot_and_lock_conflict_preserve_file(self):
        manager.save_config(self.path, None, self.template, None)
        original = self.path.read_bytes()
        self.path.write_bytes(original + b" ")
        with self.assertRaisesRegex(ValueError, "changed"):
            manager.save_config(self.path, original, self.template)
        self.path.with_name("config.json.lock").mkdir()
        with self.assertRaisesRegex(ValueError, "lock"):
            manager.save_config(self.path, self.path.read_bytes(), self.template)
        self.assertEqual(self.path.read_bytes(), original + b" ")

    def test_failed_patch_preserves_other_sections(self):
        manager.save_config(self.path, None, self.template, None)
        original = self.path.read_bytes()
        self.cli("update", "--section", "roles", data={"unknown": "claude"}, code=2)
        self.template["version"] = True
        with self.assertRaisesRegex(ValueError, "outside"):
            manager.save_config(self.path, original, self.template, "roles")
        self.assertEqual(original, self.path.read_bytes())

    def test_agy_tool_support_and_backward_compatibility(self):
        self.assertEqual(self.template["tools"]["agy"], {"command": ["agy"]})
        self.assertEqual(self.template["roles"]["coordinator"], "codex")
        self.assertEqual(self.template["roles"]["implementation"], "claude")
        self.assertEqual(self.template["roles"]["candidates"], ["codex", "claude"])
        self.cli("init", data=self.template)
        self.cli("update", "--section", "roles",
                 data={"review": "agy", "candidates": ["codex", "agy"]})
        self.cli("check")

        legacy = json.loads(json.dumps(self.template))
        del legacy["tools"]["agy"]
        manager.validate_config(self.path, legacy, complete=True)
        legacy["roles"]["review"] = "agy"
        with self.assertRaisesRegex(ValueError, "undefined tool agy"):
            manager.validate_config(self.path, legacy, "roles")

        for bad_tool in ({"command": [" "]}, None):
            with self.subTest(bad_tool=bad_tool):
                invalid = json.loads(json.dumps(self.template))
                invalid["tools"]["agy"] = bad_tool
                with self.assertRaises(ValueError):
                    manager.validate_config(self.path, invalid)

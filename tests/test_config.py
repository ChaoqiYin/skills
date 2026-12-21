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
        self.cli("update", "--section", "issueTracker", data={"app": None})
        self.assertNotIn("app", json.loads(self.path.read_bytes())["issueTracker"])

    def test_complete_tracker_and_switch_target(self):
        tracker = self.template["issueTracker"]
        tracker.update(provider="lark-base", baseToken="base", tableId="table", viewId="view",
                       url="https://example.com", acceptanceRule="Review",
                       decisionMakers=[{"personId": "person", "decisions": ["review"], "source": "owner"}])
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
        for key in ("decisionMakers", "acceptanceRule", "viewId", "url"):
            self.assertFalse(changed[key])
        for key in ("fields", "states"):
            self.assertFalse(any(changed[key].values()))
        self.cli("update", data={"issueTracker": {"baseToken": "new"}})
        self.assertIsNone(json.loads(self.path.read_bytes())["issueTracker"]["tableId"])

    def test_reject_invalid_shapes_and_references(self):
        for patch in ({"roles": {"review": "unknown"}}, {"roles": {"candidates": ["codex"]}},
                      {"tools": {"codex": {"command": [" "]}}}, {"tools": {"claude": None}},
                      {"issueTracker": {"authorization": {"execute": True}}},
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

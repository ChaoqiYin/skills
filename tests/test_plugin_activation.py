import json
from pathlib import Path
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]
PLUGIN = REPOSITORY / "plugins/bottack"


class PluginActivationTests(unittest.TestCase):
    def test_neither_client_injects_a_session_prompt(self):
        for runtime in ("claude", "codex"):
            with self.subTest(runtime=runtime):
                manifest = PLUGIN / f".{runtime}-plugin/plugin.json"
                self.assertNotIn("hooks", json.loads(manifest.read_text()))
        # Claude Code also discovers this file without a manifest entry.
        self.assertFalse((PLUGIN / "hooks/hooks.json").exists())

    def test_all_skills_require_explicit_invocation(self):
        skills = PLUGIN / "skills"
        for entry in ("setup-bot", "bot-start", "bot-mode"):
            self.assertTrue((skills / entry / "SKILL.md").is_file())
        for skill in skills.glob("*/SKILL.md"):
            with self.subTest(skill=skill.parent.name):
                prefix, header, _ = skill.read_text().split("---\n", 2)
                self.assertEqual(prefix, "")
                self.assertEqual(
                    [line for line in header.splitlines()
                     if line.startswith("disable-model-invocation:")],
                    ["disable-model-invocation: true"],
                )
                settings = (skill.parent / "agents/openai.yaml").read_text()
                self.assertRegex(settings, r"(?m)^policy:\n  allow_implicit_invocation: false$")

    def test_marketplace_and_plugin_manifests_resolve_the_same_package(self):
        claude_market = json.loads(
            (REPOSITORY / ".claude-plugin/marketplace.json").read_text()
        )
        codex_market = json.loads(
            (REPOSITORY / ".agents/plugins/marketplace.json").read_text()
        )
        claude_entry = claude_market["plugins"][0]
        codex_entry = codex_market["plugins"][0]
        self.assertEqual((REPOSITORY / claude_entry["source"]).resolve(), PLUGIN)
        self.assertEqual((REPOSITORY / codex_entry["source"]["path"]).resolve(), PLUGIN)
        self.assertEqual(claude_market["name"], codex_market["name"])
        claude_plugin = json.loads((PLUGIN / ".claude-plugin/plugin.json").read_text())
        codex_plugin = json.loads((PLUGIN / ".codex-plugin/plugin.json").read_text())
        self.assertEqual(claude_entry["name"], claude_plugin["name"])
        self.assertEqual(codex_entry["name"], codex_plugin["name"])
        self.assertEqual(claude_entry["version"], claude_plugin["version"])
        self.assertEqual(claude_plugin["version"], codex_plugin["version"])
        self.assertTrue((PLUGIN / codex_plugin["skills"] / "bot-mode/SKILL.md").is_file())


if __name__ == "__main__":
    unittest.main()

import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]
PLUGIN = REPOSITORY / "plugins/bottack"


def load_manifest(path):
    def unique_keys(pairs):
        values = dict(pairs)
        if len(values) != len(pairs):
            raise ValueError(f"Duplicate key in {path}")
        return values

    return json.loads(path.read_text(), object_pairs_hook=unique_keys)


class PluginActivationTests(unittest.TestCase):
    def test_session_start_hooks(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory).resolve()
            plugin = root / "installed plugin"
            shutil.copytree(PLUGIN / "hooks", plugin / "hooks")
            skill = plugin / "skills/bot-mode"
            skill.mkdir(parents=True)
            entries = [skill / "SKILL.md", skill / "worker.md"]
            for entry in entries:
                entry.write_text("Do not inject this file.")
            context = (plugin / "hooks/session-start-context.md").read_text()
            self.assertEqual(len(context.strip().split("\n\n")), 2)
            self.assertIn("bot-mode/SKILL.md", context)
            self.assertIn("worker.md", context)
            self.assertIn("coordinator", context)
            self.assertNotRegex(context, r"setup-bot|bot-start")

            for runtime in ("claude", "codex"):
                with self.subTest(runtime=runtime):
                    manifest = load_manifest(PLUGIN / f".{runtime}-plugin/plugin.json")
                    if runtime == "claude":
                        self.assertNotIn("hooks", manifest)
                        config = plugin / "hooks/hooks.json"
                    else:
                        config = plugin / manifest["hooks"]
                    hooks = load_manifest(config)["hooks"]
                    self.assertEqual(list(hooks), ["SessionStart"])
                    event, = hooks["SessionStart"]
                    sources = {"startup", "resume", "clear", "compact"}
                    if runtime == "codex":
                        sources.add("fork")
                    self.assertEqual(set(event["matcher"].split("|")), sources)
                    hook, = event["hooks"]
                    self.assertEqual(hook["type"], "command")

                    def run_hook(enabled=True):
                        env = dict(os.environ, CLAUDE_PLUGIN_ROOT=str(plugin))
                        env.pop("BOTTACK_SESSION_HOOK", None)
                        if not enabled:
                            env["BOTTACK_SESSION_HOOK"] = "off"
                        return subprocess.run(
                            hook["command"], shell=True, cwd=root, env=env,
                            input='{"source":"startup","prompt":"PRIVATE_PAYLOAD"}',
                            capture_output=True, text=True, timeout=5,
                        )

                    result = run_hook()
                    self.assertEqual(result.returncode, 0, result.stderr)
                    self.assertEqual(result.stdout, f"{context}\n{entries[0]}\n{entries[1]}\n")
                    disabled = run_hook(enabled=False)
                    self.assertEqual(disabled.returncode, 0, disabled.stderr)
                    self.assertEqual(disabled.stdout, "")
                    for entry in entries:
                        entry.unlink()
                        missing = run_hook()
                        self.assertNotEqual(missing.returncode, 0)
                        self.assertEqual(missing.stdout, "")
                        entry.write_text("Do not inject this file.")
            self.assertEqual(list(root.iterdir()), [plugin])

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

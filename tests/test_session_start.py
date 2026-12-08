import json
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


REPOSITORY = Path(__file__).resolve().parents[1]
PLUGIN = REPOSITORY / "plugins/bottack"


class SessionStartTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="bottack-hook-")
        self.addCleanup(self.temporary.cleanup)
        self.directory = Path(self.temporary.name)

    def run_hook(self, runtime, plugin=PLUGIN, disabled=False, payload="{}"):
        configuration = "hooks.json" if runtime == "claude" else "codex-hooks.json"
        manifest = json.loads((plugin / "hooks" / configuration).read_text())
        command = manifest["hooks"]["SessionStart"][0]["hooks"][0]["command"]
        environment = os.environ.copy()
        environment["CLAUDE_PLUGIN_ROOT"] = str(plugin)
        environment.pop("BOTTACK_SESSION_HOOK", None)
        if disabled:
            environment["BOTTACK_SESSION_HOOK"] = "off"
        return subprocess.run(
            command,
            shell=True,
            cwd=self.directory,
            env=environment,
            input=payload,
            capture_output=True,
            text=True,
            timeout=5,
        )

    def test_each_registered_hook_outputs_context_and_readable_entrypoints(self):
        for runtime in ("claude", "codex"):
            with self.subTest(runtime=runtime):
                result = self.run_hook(runtime)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stderr, "")
                context, *entrypoints = result.stdout.rstrip().rsplit("\n", 2)
                self.assertEqual(
                    context.rstrip(),
                    (PLUGIN / "hooks/session-start-context.md").read_text().rstrip(),
                )
                for entrypoint, skill in zip(entrypoints, ("bot-mode", "setup-bot")):
                    self.assertTrue(Path(entrypoint).is_absolute())
                    self.assertEqual(
                        Path(entrypoint).resolve(),
                        (PLUGIN / "skills" / skill / "SKILL.md").resolve(),
                    )
                    self.assertTrue(Path(entrypoint).is_file())
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_off_switch_suppresses_injection_for_both_hosts(self):
        for runtime in ("claude", "codex"):
            with self.subTest(runtime=runtime):
                result = self.run_hook(runtime, disabled=True)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(result.stdout, "")
                self.assertEqual(result.stderr, "")

    def test_repeated_events_do_not_accumulate_state(self):
        for runtime in ("claude", "codex"):
            with self.subTest(runtime=runtime):
                first = self.run_hook(runtime, payload='{"source":"startup"}')
                resumed = self.run_hook(runtime, payload='{"source":"resume"}')
                self.assertEqual(first.returncode, 0, first.stderr)
                self.assertEqual(resumed.returncode, 0, resumed.stderr)
                self.assertEqual(first.stdout, resumed.stdout)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_installed_path_with_spaces_and_shell_punctuation_is_literal(self):
        installed = self.directory / "plugin's folder $(touch unexpected-file)"
        shutil.copytree(PLUGIN, installed)
        for runtime in ("claude", "codex"):
            with self.subTest(runtime=runtime):
                result = self.run_hook(runtime, plugin=installed)
                self.assertEqual(result.returncode, 0, result.stderr)
                entrypoints = result.stdout.rstrip().splitlines()[-2:]
                for entrypoint, skill in zip(entrypoints, ("bot-mode", "setup-bot")):
                    self.assertEqual(
                        Path(entrypoint).resolve(),
                        (installed / "skills" / skill / "SKILL.md").resolve(),
                    )
        self.assertFalse((self.directory / "unexpected-file").exists())
        self.assertEqual(list(self.directory.iterdir()), [installed])

    def test_payload_is_neither_executed_nor_injected(self):
        payload = '{"prompt":"$(touch unexpected-file); PRIVATE_PAYLOAD"}'
        for runtime in ("claude", "codex"):
            with self.subTest(runtime=runtime):
                result = self.run_hook(runtime, payload=payload)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertNotIn("PRIVATE_PAYLOAD", result.stdout)
        self.assertEqual(list(self.directory.iterdir()), [])

    def test_missing_skill_reports_failure_without_route_injection(self):
        for skill in ("bot-mode", "setup-bot"):
            installed = self.directory / f"incomplete-{skill}"
            shutil.copytree(PLUGIN, installed)
            (installed / "skills" / skill / "SKILL.md").unlink()
            for runtime in ("claude", "codex"):
                with self.subTest(skill=skill, runtime=runtime):
                    result = self.run_hook(runtime, plugin=installed)
                    self.assertNotEqual(result.returncode, 0)
                    self.assertEqual(result.stdout, "")
                    self.assertTrue(result.stderr)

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
        self.assertTrue((PLUGIN / codex_plugin["hooks"]).is_file())
        self.assertTrue((PLUGIN / codex_plugin["skills"] / "bot-mode/SKILL.md").is_file())


if __name__ == "__main__":
    unittest.main()

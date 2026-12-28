"""Check isolated project credential sources and setup."""

from concurrent.futures import ThreadPoolExecutor
import importlib.util
import os
from pathlib import Path
import subprocess
import tempfile
import unittest
from unittest.mock import patch


SCRIPT = Path(__file__).resolve().parents[1] / "plugins/bottack/skills/lark-issue-tracker/scripts/credentials.py"
SPEC = importlib.util.spec_from_file_location("credentials", SCRIPT)
credentials = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(credentials)


class CredentialTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.config = dict(envFile=".bottack/.env", issueTracker=dict(
            provider="lark-base", identity="bot",
            app=dict(appIdEnv="${LOCAL_ID}", appSecretEnv="${LOCAL_KEY}")))

    def test_path_required_even_with_project_file_and_environment(self):
        credentials.prepare(self.root, self.config)
        (self.root / ".bottack/.env").write_text("LOCAL_ID=file\nLOCAL_KEY=key")
        missing = self.config.copy()
        del missing["envFile"]
        invalid = [missing] + [dict(self.config, envFile=v) for v in (None, "", "  ", False, 1)]
        with patch.dict(os.environ, LOCAL_ID="global", LOCAL_KEY="other"):
            for app in invalid:
                for operation in (credentials.prepare, credentials.application):
                    with self.subTest(app=app, operation=operation.__name__):
                        with self.assertRaisesRegex(ValueError, "envFile"):
                            operation(self.root, app)

    def test_shared_file_across_sections(self):
        command = ["tool", "${LOCAL_ID}", "${OTHER}"]
        self.config["tools"] = {"example": {"command": command}}
        credentials.prepare(self.root, self.config)
        path = self.root / ".bottack/.env"
        self.assertEqual(path.read_text(), "LOCAL_ID=\nLOCAL_KEY=\nOTHER=\n")
        path.write_text("LOCAL_ID=one\nLOCAL_KEY=two\nOTHER=three")
        resolved = credentials.resolve(self.root, self.config, self.config["tools"])
        self.assertEqual(resolved["example"]["command"], ["tool", "one", "three"])
        self.assertEqual(credentials.application(self.root, self.config)["app_id"], "one")
        self.assertEqual(command[1], "${LOCAL_ID}")

    def test_disabled_tracker_does_not_require_credentials(self):
        self.config["issueTracker"]["provider"] = "none"
        self.config["issueTracker"].pop("app")
        credentials.prepare(self.root, self.config)
        self.assertFalse((self.root / ".bottack/.env").exists())

    def test_enabled_tracker_requires_app_configuration(self):
        missing = self.config.copy()
        missing["issueTracker"] = dict(self.config["issueTracker"])
        missing["issueTracker"].pop("app")
        for config in (missing, dict(self.config, issueTracker=dict(
                self.config["issueTracker"], app=None))):
            for operation in (credentials.prepare, credentials.application):
                with self.subTest(operation=operation.__name__, config=config):
                    with self.assertRaisesRegex(ValueError, "issueTracker.app"):
                        operation(self.root, config)
        self.assertFalse((self.root / ".bottack/.env").exists())

    def test_nested_path_is_rejected(self):
        self.config["issueTracker"]["app"]["envFile"] = self.config.pop("envFile")
        with self.assertRaises(ValueError):
            credentials.prepare(self.root, self.config)

    def test_concurrent_projects(self):
        def read(name):
            project = self.root / name
            project.mkdir()
            (project / ".env.local").write_text(
                f'export LOCAL_ID="{name}" # note\nLOCAL_KEY=\'key#{name}\'\nOTHER=x\n')
            return credentials.application(project, dict(self.config, envFile=".env.local"))
        with patch.dict(os.environ, LOCAL_ID="global", LOCAL_KEY="other"):
            with ThreadPoolExecutor(2) as pool:
                result = list(pool.map(read, ["one", "two"]))
            self.assertEqual(result, [dict(app_id=i, app_secret="key#" + i) for i in ["one", "two"]])
            self.assertEqual(os.environ["LOCAL_ID"], "global")

    def test_partial_and_duplicate_assignments_never_use_environment(self):
        path = self.root / "local"
        with patch.dict(os.environ, LOCAL_KEY="global"):
            for body in ("LOCAL_ID=a", "LOCAL_ID=a\nLOCAL_KEY=x\nLOCAL_KEY=y"):
                path.write_text(body)
                with self.assertRaises(ValueError):
                    credentials.application(self.root, dict(self.config, envFile=str(path)))

    def test_setup_preserves_file_and_ignores_it(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        credentials.prepare(self.root, self.config)
        path = self.root / ".bottack/.env"
        self.assertEqual(path.read_text(), "LOCAL_ID=\nLOCAL_KEY=\n")
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        subprocess.run(["git", "check-ignore", "-q", ".bottack/.env"], cwd=self.root, check=True)
        path.write_text("LOCAL_ID=one\nLOCAL_KEY=two")
        credentials.prepare(self.root, self.config)
        self.assertEqual(credentials.application(self.root, self.config)["app_secret"], "two")
        self.assertEqual((self.root / ".gitignore").read_text(), "/.bottack/.env\n")

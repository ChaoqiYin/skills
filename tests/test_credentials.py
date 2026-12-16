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
        self.app = dict(envFile=".bottack/.env", appIdEnv="${LOCAL_ID}", appSecretEnv="${LOCAL_KEY}")

    def test_path_required_even_with_project_file_and_environment(self):
        credentials.prepare(self.root, self.app)
        (self.root / ".bottack/.env").write_text("LOCAL_ID=file\nLOCAL_KEY=key")
        missing = self.app.copy()
        del missing["envFile"]
        invalid = [missing] + [dict(self.app, envFile=v) for v in (None, "", "  ", False, 1)]
        with patch.dict(os.environ, LOCAL_ID="global", LOCAL_KEY="other"):
            for app in invalid:
                for operation in (credentials.prepare, credentials.resolve):
                    with self.subTest(app=app, operation=operation.__name__):
                        with self.assertRaisesRegex(ValueError, "envFile"):
                            operation(self.root, app)

    def test_concurrent_projects(self):
        def read(name):
            project = self.root / name
            project.mkdir()
            (project / ".env.local").write_text(
                f'export LOCAL_ID="{name}" # note\nLOCAL_KEY=\'key#{name}\'\nOTHER=x\n')
            return credentials.resolve(project, dict(self.app, envFile=".env.local"))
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
                    credentials.resolve(self.root, dict(self.app, envFile=str(path)))

    def test_setup_preserves_file_and_ignores_it(self):
        subprocess.run(["git", "init", "-q"], cwd=self.root, check=True)
        credentials.prepare(self.root, self.app)
        path = self.root / ".bottack/.env"
        self.assertEqual(path.read_text(), "LOCAL_ID=\nLOCAL_KEY=\n")
        self.assertEqual(path.stat().st_mode & 0o077, 0)
        subprocess.run(["git", "check-ignore", "-q", ".bottack/.env"], cwd=self.root, check=True)
        path.write_text("LOCAL_ID=one\nLOCAL_KEY=two")
        credentials.prepare(self.root, self.app)
        self.assertEqual(credentials.resolve(self.root, self.app)["app_secret"], "two")
        self.assertEqual((self.root / ".gitignore").read_text(), "/.bottack/.env\n")

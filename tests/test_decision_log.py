"""Exercise the decision-log script in isolated directories and Git repositories."""

from datetime import datetime
import os
from pathlib import Path
import shutil
import subprocess
import tempfile
import unittest


SCRIPT = (
    Path(__file__).resolve().parents[1]
    / "plugins/bottack/skills/show-me-your-work/scripts/log.sh"
)
HEADER = "ts\tphase\tdecision\twhy\tevidence\tresult"


class DecisionLogTests(unittest.TestCase):
    def setUp(self):
        self.temporary = tempfile.TemporaryDirectory(prefix="bottack-log-")
        self.addCleanup(self.temporary.cleanup)
        self.root = Path(self.temporary.name)
        self.log = self.root / "logs with spaces" / "task's $(touch unexpected-file).tsv"

    def append(self, *cells, environment=None):
        return subprocess.run(
            ["bash", str(SCRIPT), str(self.log), *cells],
            cwd=self.root,
            env=environment,
            capture_output=True,
            text=True,
            timeout=10,
        )

    def rows(self):
        return [line.split("\t") for line in self.log.read_text().splitlines()]

    def test_initializes_once_and_preserves_existing_rows(self):
        cells = ("design", "choose one owner", "avoid shared state", "design.md", "open")
        first = self.append(*cells)
        self.assertEqual(first.returncode, 0, first.stderr)
        before = self.log.read_bytes()
        second = self.append("verify", "run checks", "prove behavior", "checks.log", "PASS")
        self.assertEqual(second.returncode, 0, second.stderr)
        self.assertTrue(self.log.read_bytes().startswith(before))
        rows = self.rows()
        self.assertEqual("\t".join(rows[0]), HEADER)
        self.assertEqual(len(rows), 3)
        self.assertEqual(rows[1][1:], list(cells))
        self.assertEqual(len(rows[2]), 6)
        self.assertIsNotNone(datetime.fromisoformat(rows[1][0]).tzinfo)
        self.assertFalse((self.root / "unexpected-file").exists())

    def test_cells_remain_single_line_and_cannot_be_spreadsheet_formulas(self):
        result = self.append("=SUM(1)", "+value", "-value", "@record", '"quoted\tline\nnext\rend')
        self.assertEqual(result.returncode, 0, result.stderr)
        rows = self.rows()
        self.assertEqual(len(rows), 2)
        self.assertEqual(rows[1][1:], ["'=SUM(1)", "'+value", "'-value", "'@record", '\'"quoted line next end'])

    def test_unicode_survives_perl_unicode_settings_and_fallback(self):
        cells = ("verify", "\u4e2d\u6587", "\U0001f680", "evidence.txt", "PASS")
        for settings in ({"PERL_UNICODE": "SD"}, {"PERL5OPT": "--bottack-invalid-option"}):
            with self.subTest(settings=settings):
                environment = dict(os.environ, **settings)
                result = self.append(*cells, environment=environment)
                self.assertEqual(result.returncode, 0, result.stderr)
                self.assertEqual(self.rows()[-1][1:], list(cells))

    @unittest.skipUnless(shutil.which("git"), "Git is required")
    def test_untracked_log_is_excluded_without_changing_gitignore(self):
        subprocess.run(["git", "init", "--quiet", str(self.root)], check=True, capture_output=True)
        ignore = self.root / ".gitignore"
        ignore.write_text("build/\n")
        self.log = self.root / "audit" / "task.tsv"
        result = self.append("start", "begin", "task requested", "run-1", "open")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(ignore.read_text(), "build/\n")
        status = subprocess.run(
            ["git", "status", "--porcelain", "--", str(self.log.relative_to(self.root))],
            cwd=self.root,
            capture_output=True,
            text=True,
            check=True,
        )
        self.assertEqual(status.stdout, "")

    @unittest.skipUnless(shutil.which("git"), "Git is required")
    def test_tracked_log_does_not_change_exclusions(self):
        subprocess.run(["git", "init", "--quiet", str(self.root)], check=True, capture_output=True)
        self.log = self.root / "tracked.tsv"
        self.log.write_text(HEADER + "\n")
        subprocess.run(["git", "add", "tracked.tsv"], cwd=self.root, check=True, capture_output=True)
        exclude = self.root / ".git/info/exclude"
        before = exclude.read_bytes()
        result = self.append("verify", "check", "task", "output.log", "PASS")
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(exclude.read_bytes(), before)
        self.assertEqual(len(self.rows()), 2)

    def test_invalid_arguments_do_not_create_a_log(self):
        result = self.append("start")
        self.assertNotEqual(result.returncode, 0)
        self.assertFalse(self.log.exists())


if __name__ == "__main__":
    unittest.main()

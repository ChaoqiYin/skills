import json
from pathlib import Path
import subprocess
import sys
import tempfile
import unittest


PLUGIN = Path(__file__).resolve().parents[1] / "plugins/bottack"
SCRIPT = PLUGIN / "skills/setup-bot/scripts/repository.py"
DELIVERY = {"commit", "push", "createPullRequest", "updatePullRequest"}
RESTRICTED = {"forcePush", "pushProtectedBranch", "deploy"}


class RepositoryTests(unittest.TestCase):
    def check(self, config, *args, code=0):
        with tempfile.TemporaryDirectory() as folder:
            path = Path(folder) / "config.json"
            original = json.dumps(config)
            path.write_text(original)
            result = subprocess.run([sys.executable, SCRIPT, path, *args],
                                    capture_output=True, text=True)
            self.assertEqual(result.returncode, code, result.stderr)
            self.assertEqual(path.read_text(), original)
            if code != 2:
                return json.loads(result.stdout)

    def test_repository_grants_default_to_disabled(self):
        template = json.loads((PLUGIN / "config.json").read_text())
        expected = dict.fromkeys(DELIVERY | RESTRICTED, False)
        self.assertEqual(template["repository"]["authorization"], expected)
        del template["repository"]
        template["issueTracker"]["authorization"]["execute"] = True
        self.assertEqual(self.check(template)["repository"]["authorization"], expected)

    def test_delivery_and_revocation(self):
        repo = self.check({}, "--preview", "delivery")["repository"]
        self.assertEqual({k for k, v in repo["authorization"].items() if v}, DELIVERY)
        config = {"repository": repo}
        self.assertEqual(self.check(config, "--require", *sorted(DELIVERY))["missing"], [])
        off = self.check(config, "--preview", "disabled")["repository"]
        self.assertFalse(any(off["authorization"].values()))

    def test_independent_grants(self):
        config = {"repository": {"authorization": {"commit": True, "updatePullRequest": True}}}
        self.check(config, "--require", "commit", "updatePullRequest")
        result = self.check(config, "--require", "commit", "push", "createPullRequest", code=1)
        self.assertEqual(result["missing"], ["push", "createPullRequest"])

    def test_reject_invalid_grants(self):
        for grants in [{"push": "false"}, {"commit": 1}, {"unknown": True}, None,
                       {"merge": False}, {"merge": True},
                       *({key: True} for key in RESTRICTED)]:
            with self.subTest(grants=grants):
                self.check({"repository": {"authorization": grants}}, code=2)

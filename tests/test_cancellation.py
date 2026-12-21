"""Offline cancellation planning against confirmed platform observations."""

import json
from pathlib import Path
import subprocess
import sys
import unittest


SCRIPT = Path(__file__).resolve().parents[1] / "plugins/bottack/skills/cleanup/scripts/cancellation.py"
HEAD = "a" * 40
URL = "https://example.org/team/repo/pulls/12"
SCOPE = dict(record="app/table/record", source="example.org/team/fork", branch="task/12",
             destination="example.org/team/repo", target="develop", head=HEAD, pullRequest=URL)


class CancellationTests(unittest.TestCase):
    def check(self, fails=False, **updates):
        data = dict(state="cancelled", writersStopped=True, reconciled=True,
                    expected=SCOPE, actual=SCOPE, defaultBranch="stable", protected=False,
                    shared=False, exclusive=True, status="closed", merged=False, reopened=False,
                    mergePending=False, branchAbsent=False, branchHead=HEAD,
                    conditionalDelete=True, historyRetained=True)
        data.update(updates)
        result = subprocess.run([sys.executable, "-B", SCRIPT], input=json.dumps(data),
                                text=True, capture_output=True, timeout=10)
        if fails:
            self.assertNotEqual(result.returncode, 0, updates)
            self.assertFalse(result.stdout)
        else:
            self.assertEqual(result.returncode, 0, result.stderr)
            return json.loads(result.stdout)

    def test_close_recheck_delete_and_reconcile(self):
        self.assertEqual(self.check(status="open"),
                         dict(action="closePullRequest", url=URL, head=HEAD))
        self.assertEqual(self.check(), dict(
            action="deleteBranch", source=SCOPE["source"], branch=SCOPE["branch"], expectedHead=HEAD))
        self.assertEqual(self.check(branchAbsent=True, branchHead=None), dict(action="complete"))
        self.check(fails=True, status="absent")
        scope = dict(SCOPE, pullRequest=None)
        self.assertEqual(self.check(expected=scope, actual=scope, status="absent")["action"],
                         "deleteBranch")
        self.check(fails=True, expected=scope, actual=scope, status="open")

    def test_absent_branch_still_requires_durable_history(self):
        for retained in (False, None, 1):
            self.check(fails=True, branchAbsent=True, branchHead=None, historyRetained=retained)

    def test_unsafe_or_unknown(self):
        for key, value in dict(state="ready", writersStopped=False, reconciled=False,
                               merged=True, reopened=True, mergePending=True, shared=True,
                               exclusive=False, protected=True, defaultBranch="task/12",
                               status="merged", branchHead="b" * 40,
                               conditionalDelete=False, historyRetained=False).items():
            with self.subTest(key=key):
                self.check(fails=True, **{key: value})
                self.check(fails=True, **{key: None})

    def test_bind_remote_and_task(self):
        for key in SCOPE:
            self.check(fails=True, actual=dict(SCOPE, **{key: "different"}))
        for branch in ("main", "master", "develop", "refs/heads/main"):
            scope = dict(SCOPE, branch=branch)
            self.check(fails=True, expected=scope, actual=scope)
        scope = dict(SCOPE, head="abcd")
        self.check(fails=True, expected=scope, actual=scope, branchHead="abcd")

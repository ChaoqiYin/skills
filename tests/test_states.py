import importlib.util
import json
from pathlib import Path
import unittest


TRACKER = Path(__file__).resolve().parents[1] / "plugins/bottack/skills/lark-issue-tracker"
SPEC = importlib.util.spec_from_file_location("states", TRACKER / "scripts/states.py")
states = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(states)


class StateTests(unittest.TestCase):
    def test_state_coverage_and_return_paths(self):
        labels = json.loads((TRACKER / "assets/table-ui.json").read_text())["states"]
        self.assertEqual(set(labels), set(states.NEXT))
        for source, targets in states.NEXT.items():
            for target in targets:
                self.assertEqual(states.check(source, target), {"from": source, "to": target})
        for source in ("awaiting_acceptance", "awaiting_merge"):
            states.check(source, "in_review")
            states.check(source, "in_progress")

    def test_bot_cannot_grant_merge_or_skip_review(self):
        for source, target in (("awaiting_acceptance", "awaiting_merge"), ("in_progress", "done"),
                               ("in_review", "done"), ("done", "blocked"), ("cancelled", "in_progress"),
                               ("unknown", "ready"), ("pending", "pending")):
            with self.subTest(source=source, target=target), self.assertRaises(ValueError):
                states.check(source, target)

    def test_resume_only_recorded_state(self):
        for state in states.ACTIVE:
            states.check(state, "blocked")
            states.check("blocked", state, state)
            with self.assertRaises(ValueError):
                states.check("blocked", state)
        for target, resume in (("ready", "in_review"), ("done", "done"), ("blocked", "blocked"),
                               ("awaiting_merge", "awaiting_acceptance")):
            with self.assertRaises(ValueError):
                states.check("blocked", target, resume)
        with self.assertRaises(ValueError):
            states.check("awaiting_acceptance", "awaiting_merge", "awaiting_merge")

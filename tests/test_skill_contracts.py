import json
import re
import unittest
from pathlib import Path


ROOT = Path(__file__).resolve().parents[1]
PLUGIN = ROOT / "plugins/bottack"
SKILLS = PLUGIN / "skills"
TRACKER = SKILLS / "lark-issue-tracker"


class SkillContracts(unittest.TestCase):
    def test_skill_names_and_local_references(self):
        for skill in SKILLS.glob("*/SKILL.md"):
            self.assertIn(f"\nname: {skill.parent.name}\n", skill.read_text())
        for page in [ROOT / "README.md", *SKILLS.rglob("*.md")]:
            for link in re.findall(r"\]\(([^)]+)\)", page.read_text()):
                if "://" in link:
                    continue
                path, _, anchor = link.partition("#")
                target = page.parent / path if path else page
                with self.subTest(page=page, link=link):
                    self.assertTrue(target.exists())
                    if anchor:
                        titles = re.findall(r"^#+ (.+)$", target.read_text(), re.M)
                        self.assertIn(anchor, [t.lower().replace(" ", "-") for t in titles])

    def test_state_coverage_and_recovery_targets(self):
        config = json.loads((PLUGIN / "models.json").read_text())["issueTracker"]
        labels = json.loads((TRACKER / "assets/table-ui.json").read_text())
        schema = json.loads((TRACKER / "assets/handoff.schema.json").read_text())
        delivery = (TRACKER / "references/delivery.md").read_text()
        states = set(config["states"])
        self.assertEqual(set(labels["states"]), states)
        self.assertEqual(set(labels["fields"]), set(config["fields"]))
        self.assertCountEqual(re.findall(r"^\| `([a-z_]+)` \|", delivery, re.M), states)
        self.assertEqual(set(schema["properties"]["resumeState"]["enum"]),
                         (states - {"done", "cancelled", "blocked"}) | {"unknown"})

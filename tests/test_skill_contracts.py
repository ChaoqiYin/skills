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
        config = json.loads((PLUGIN / "config.json").read_text())["issueTracker"]
        labels = json.loads((TRACKER / "assets/table-ui.json").read_text())
        schema = json.loads((TRACKER / "assets/handoff.schema.json").read_text())
        delivery = (TRACKER / "references/delivery.md").read_text()
        states = set(config["states"])
        self.assertEqual(set(labels["states"]), states)
        self.assertEqual(set(labels["fields"]), set(config["fields"]))
        self.assertCountEqual(re.findall(r"^\| `([a-z_]+)` \|", delivery, re.M), states)
        self.assertEqual(set(schema["properties"]["resumeState"]["enum"]),
                         (states - {"done", "cancelled", "blocked"}) | {"unknown"})

    def test_review_handoff_before_acceptance(self):
        routing = (SKILLS / "bot-mode/references/routing.md").read_text()
        delivery = (TRACKER / "references/delivery.md").read_text()
        rules = {row.split("|")[1].strip(): row for row in routing.splitlines()
                 if row.startswith("| R")}
        self.assertIn("`in_review`", rules["R8"])
        self.assertIn("`review`", rules["R8"])
        self.assertIn("R8", rules["R9"])
        self.assertIn("`verification`", rules["R9"])
        row = next(line for line in delivery.splitlines() if line.startswith("| `in_review`"))
        anchor = re.search(r"\]\(#([^)]+)\)", row).group(1)
        stage = delivery.split("## " + anchor + "\n", 1)[1].split("\n## ", 1)[0]
        self.assertLess(stage.index("`review`"), stage.index("`PASS`"))
        self.assertLess(stage.index("`PASS`"), stage.index("`verification`"))

    def test_verification_paths_share_environment_preparation(self):
        policy = SKILLS / "autonomous-execution/SKILL.md"
        for name in ("bot-mode/references/execution.md",
                     "create-verification-skill/SKILL.md",
                     "verification-video/SKILL.md",
                     "lark-issue-tracker/references/delivery.md",
                     "lark-issue-tracker/references/blockers.md"):
            page = SKILLS / name
            with self.subTest(name=name):
                links = re.findall(r"\]\(([^)#]+)#[^)]+\)", page.read_text())
                self.assertIn(policy, [(page.parent / link).resolve() for link in links])

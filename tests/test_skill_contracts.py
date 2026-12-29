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
        schema = json.loads((SKILLS / "bot-mode/assets/handoff.schema.json").read_text())
        delivery = (TRACKER / "references/states.md").read_text()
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
        states = (TRACKER / "references/states.md").read_text()
        row = next(line for line in states.splitlines() if line.startswith("| `in_review`"))
        anchor = re.search(r"\]\(delivery.md#([^)]+)\)", row).group(1)
        stage = delivery.split("## " + anchor + "\n", 1)[1].split("\n## ", 1)[0]
        self.assertLess(stage.index("`review`"), stage.index("`PASS`"))
        self.assertLess(stage.index("`PASS`"), stage.index("`verification`"))

    def test_local_changes_have_independent_workers(self):
        routing = (SKILLS / "bot-mode/references/routing.md").read_text()
        rows = [line.split("|") for line in routing.splitlines() if line.startswith("| R")]
        self.assertEqual([row[1].strip() for row in rows], [f"R{i}" for i in range(1, 15)])
        self.assertIn("`implementation`", rows[4][3])
        self.assertNotIn("`coordinator`", rows[4][3])
        self.assertIn("`verification`", rows[8][3])
        self.assertIn("blockers.md", rows[12][4])
        workflow = (SKILLS / "bot-mode/SKILL.md").read_text()
        self.assertIn("(references/routing.md)", workflow)
        for role in ("`implementation`", "`verification`"):
            self.assertIn(role, workflow)

    def test_start_delegates_to_the_existing_workflow(self):
        start = (SKILLS / "bot-start/SKILL.md").read_text()
        workflow = (SKILLS / "bot-mode/SKILL.md").read_text()
        handoff = (SKILLS / "bot-mode/references/execution.md").read_text()
        repository = (SKILLS / "bot-mode/references/repository.md").read_text()
        link = re.search(r"\(\.\./bot-mode/references/repository\.md#([^)]+)\)", start)
        self.assertIsNotNone(link)
        self.assertLess(link.start(), start.index("(../bot-mode/SKILL.md)"))
        sync = repository.split("## " + link.group(1) + "\n", 1)[1].split("\n## ", 1)[0]
        self.assertLess(sync.index("git fetch"), sync.index("git merge --ff-only --no-overwrite-ignore"))
        self.assertNotIn("git fetch", start)
        self.assertNotIn("git merge", start)
        self.assertIn("(../bot-mode/SKILL.md#", start)
        self.assertRegex(start, r"\b5\b")
        self.assertIn("(../bot-start/SKILL.md)", workflow)
        self.assertIn("`bot-start`", handoff.split("\n## ", 2)[1])
        self.assertNotIn("startup", json.loads((PLUGIN / "config.json").read_text()))

    def test_setup_stays_outside_engineering_dispatch(self):
        setup = (SKILLS / "setup-bot/SKILL.md").read_text()
        self.assertIn("(references/upgrade.md)", setup)
        self.assertNotIn("../bot-mode/SKILL.md", setup)
        self.assertNotIn("../bot-mode/references/execution.md", setup)
        for filename in ("AGENTS.md", "CLAUDE.md"):
            lines = [line for line in setup.splitlines() if filename in line]
            self.assertEqual(len(lines), 1)
            self.assertNotIn("bottack:", lines[0])

    def test_direct_api_only_docs_and_credentials_contract(self):
        pages = [ROOT / "README.md", *SKILLS.rglob("*.md")]
        forbidden = ("lark-cli", "lark-drive", "lark-shared", "lark-contact",
                     "--as bot", "--format json", "\u63a5\u5165\u65b9\u5f0f",
                     "\"app\":null", "app:null")
        for page in pages:
            text = page.read_text()
            for phrase in forbidden:
                with self.subTest(page=page.relative_to(ROOT), phrase=phrase):
                    self.assertNotIn(phrase, text)
        configuration = (TRACKER / "references/configuration.md").read_text()
        for phrase in ("issueTracker.app", "envFile", "\u65e7\u9879\u76ee\u8fc1\u79fb"):
            self.assertIn(phrase, configuration)
        schema = json.loads((SKILLS / "setup-bot/assets/config.schema.json").read_text())
        self.assertEqual(schema["allOf"][0]["then"]["required"], ["envFile"])
        self.assertEqual(
            schema["properties"]["issueTracker"]["allOf"][0]["then"]["required"], ["app"])

    def test_workflow_handoff_and_conditional_skill_paths(self):
        references = SKILLS / "bot-mode/references"
        execution = (references / "execution.md").read_text()
        self.assertIn("(../SKILL.md)", execution)
        self.assertIn("(../worker.md)", execution)
        self.assertIn("`bot-mode`", execution.split("(../worker.md)", 1)[1])
        routing = (references / "routing.md").read_text()
        rules = {row.split("|")[1].strip(): row.split("|")[4]
                 for row in routing.splitlines() if row.startswith("| R")}
        expected = {
            "R1": ["how", "why"], "R2": ["architect"], "R4": ["how", "why"],
            "R6": ["arena"], "R7": ["swarm"], "R8": ["interrogate"],
            "R9": ["create-verification-skill"], "R10": ["show-me-your-work"],
            "R11": ["setup-bot"], "R12": ["lark-issue-tracker"], "R14": ["cleanup"],
        }
        for rule, cell in rules.items():
            with self.subTest(rule=rule):
                links = re.findall(r"\]\(([^)]+/SKILL\.md)\)", cell)
                self.assertCountEqual(
                    [(references / link).resolve() for link in links],
                    [SKILLS / name / "SKILL.md" for name in expected.get(rule, [])],
                )

    def test_task_type_template_and_parent_record_contract(self):
        labels = json.loads((TRACKER / "assets/table-ui.json").read_text())
        config = json.loads((PLUGIN / "config.json").read_text())["issueTracker"]
        schema = json.loads(
            (SKILLS / "setup-bot/assets/config.schema.json").read_text())
        self.assertEqual(labels["taskTypes"], ["缺陷", "需求", "任务"])
        self.assertEqual(labels["fields"]["parentRecord"], "\u7236\u8bb0\u5f55")
        self.assertIn("parentRecord", config["fields"])
        self.assertIsNone(config["fields"]["parentRecord"])
        self.assertIn(
            "parentRecord",
            schema["properties"]["issueTracker"]["properties"]["fields"]["properties"])
        self.assertEqual(len(labels["fields"]), 12)
        self.assertEqual(set(labels["fields"]), set(config["fields"]))
        configuration = (TRACKER / "references/configuration.md").read_text()
        self.assertIn("\u5341\u4e8c\u5217", configuration)
        self.assertIn("parentRecord", configuration)
        self.assertIn(labels["fields"]["parentRecord"], configuration)
        claiming = (TRACKER / "references/claiming.md").read_text()
        self.assertTrue((TRACKER / "references/child-records.md").is_file())
        self.assertNotIn("--view-id", claiming)
        self.assertNotIn("view-get-filter", claiming)
        script = (TRACKER / "scripts/claim.py").read_text()
        self.assertIn("TASK_TYPE = \"任务\"", script)

    def test_claiming_rules_use_one_shared_script_and_docs(self):
        tracker = SKILLS / "lark-issue-tracker"
        claiming = (tracker / "references/claiming.md").read_text()
        start = (SKILLS / "bot-start/SKILL.md").read_text()
        workflow = (SKILLS / "bot-mode/SKILL.md").read_text()
        for script in ("claim.py", "child_record.py", "hierarchy.py", "record_ops.py"):
            self.assertTrue((tracker / "scripts" / script).is_file())
        for page in (start, workflow):
            self.assertIn("claiming.md", page)
            self.assertIn("claim.py", page)
            self.assertNotIn("视图", page)
        for phrase in ("分页", "单条记录", "记录 ID", "状态"):
            self.assertIn(phrase, start)
        for phrase in ("scan", "check", "verify", "promote", "不按新领单条件过滤"):
            self.assertIn(phrase, claiming)

    def test_verification_paths_share_environment_preparation(self):
        policy = SKILLS / "autonomous-execution/SKILL.md"
        for name in ("bot-mode/references/verification.md",
                     "create-verification-skill/SKILL.md",
                     "verification-video/SKILL.md",
                     "lark-issue-tracker/references/delivery.md",
                     "bot-mode/references/blockers.md"):
            page = SKILLS / name
            with self.subTest(name=name):
                links = re.findall(r"\]\(([^)#]+)#[^)]+\)", page.read_text())
                self.assertIn(policy, [(page.parent / link).resolve() for link in links])

    def test_agy_reference_is_linked_from_execution_and_tools(self):
        agy_ref = SKILLS / "bot-mode/references/agy.md"
        self.assertTrue(agy_ref.is_file())
        for path in (SKILLS / "bot-mode/references/execution.md",
                     SKILLS / "setup-bot/references/tools.md"):
            with self.subTest(page=path.relative_to(ROOT)):
                links = re.findall(r"\]\(([^)#]+\.md)\)", path.read_text())
                self.assertIn(agy_ref.resolve(),
                              [(path.parent / link).resolve() for link in links])

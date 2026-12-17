"""User-facing CLI journey tests used by the v5.1 VERIFY gate."""
import json
import re
import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]


class CliJourneyTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.project = Path(self.temp.name)
        (self.project / "scripts").mkdir()
        (self.project / "docs" / "features" / "template").mkdir(parents=True)

        shutil.copy2(ROOT / ".ai-workflow.yaml", self.project / ".ai-workflow.yaml")
        shutil.copy2(ROOT / "scripts" / "ai-feature.py", self.project / "scripts" / "ai-feature.py")
        shutil.copy2(
            ROOT / "docs" / "features" / "template" / "LEAN.md",
            self.project / "docs" / "features" / "template" / "LEAN.md"
        )
        shutil.copy2(
            ROOT / "docs" / "features" / "template" / "README.md",
            self.project / "docs" / "features" / "template" / "README.md"
        )
        (self.project / "docs" / "FEATURE_MAP.md").write_text(
            "# Feature Map\n\n## User-facing Features\n| Action | Outcome |\n|---|---|\n",
            encoding="utf-8"
        )

    def tearDown(self):
        self.temp.cleanup()

    def run_cli(self, *args):
        return subprocess.run(
            [sys.executable, str(self.project / "scripts" / "ai-feature.py"), *args],
            cwd=str(self.project),
            capture_output=True,
            text=True,
            check=False
        )

    def test_start_and_status_journey(self):
        started = self.run_cli("start", "FLOW-001", "--tier", "normal")
        self.assertEqual(started.returncode, 0, started.stderr)
        self.assertIn("Started feature FLOW-001", started.stdout)
        self.assertTrue((self.project / "docs" / "features" / "FLOW-001" / "README.md").is_file())

        status = self.run_cli("status")
        self.assertEqual(status.returncode, 0, status.stderr)
        self.assertIn("Active ticket:         FLOW-001", status.stdout)
        self.assertIn("Phase:                 analysis", status.stdout)
        self.assertIn("Risk tier:             normal", status.stdout)

    def test_v51_configuration_is_accepted_by_cli(self):
        result = self.run_cli("validate-config")
        self.assertEqual(result.returncode, 0, result.stdout + result.stderr)
        self.assertIn("Configuration valid (v5.1.0)", result.stdout)


    def use_v50_config(self, verify_command):
        config = (ROOT / ".ai-workflow.yaml").read_text(encoding="utf-8")
        config = config.replace('version: "5.1.0"', 'version: "5.0.0"')
        config = re.sub(r"(?m)^  verify_commands: .*$", "  verify_commands: [" + json.dumps(verify_command) + "]", config)
        (self.project / ".ai-workflow.yaml").write_text(config, encoding="utf-8")
        (self.project / "docs" / "FEATURE_MAP.md").unlink()

    def move_to_verify(self, ticket):
        started = self.run_cli("start", ticket, "--tier", "normal")
        self.assertEqual(started.returncode, 0, started.stderr)
        state_path = self.project / ".ai-workflow" / "state" / "features" / f"{ticket}.json"
        state = json.loads(state_path.read_text(encoding="utf-8"))
        state["phase"] = "verify"
        state_path.write_text(json.dumps(state), encoding="utf-8")
        ssot = self.project / "docs" / "features" / ticket / "README.md"
        text = ssot.read_text(encoding="utf-8")
        text = text.replace("**Test Commands and Results:**", "**Test Commands and Results:**\npytest passed")
        text = text.replace("**Runtime Check:**", "**Runtime Check:**\nCustomer list loads")
        text = text.replace("**Known Limitations / Unverified Items:**", "**Known Limitations / Unverified Items:**\nNone.")
        ssot.write_text(text, encoding="utf-8")
        return state_path

    def test_v50_config_verifies_with_v5_rules(self):
        self.use_v50_config("python -m compileall -q scripts")
        state_path = self.move_to_verify("LEG-001")
        approved = self.run_cli("approve", "verify")
        self.assertEqual(approved.returncode, 0, approved.stdout + approved.stderr)
        self.assertEqual(json.loads(state_path.read_text(encoding="utf-8"))["phase"], "learn")
        self.assertFalse((self.project / "artifacts").exists(), "v5.0 checks must not write v5.1 evidence logs")

    def test_v50_config_still_blocks_on_failing_checks(self):
        self.use_v50_config("python -m no_such_module_for_v50_test")
        self.move_to_verify("LEG-002")
        blocked = self.run_cli("approve", "verify")
        self.assertNotEqual(blocked.returncode, 0)
        self.assertIn("configured checks failed", blocked.stderr)
        self.assertNotIn("Feature Map", blocked.stderr)


if __name__ == "__main__":
    unittest.main()

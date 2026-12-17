"""User-facing CLI journey tests used by the v5.1 VERIFY gate."""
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


if __name__ == "__main__":
    unittest.main()

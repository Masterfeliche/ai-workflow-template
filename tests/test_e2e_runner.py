import tempfile
import unittest
from pathlib import Path
import sys

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
from run_e2e import resolve_command

class E2ERunnerTests(unittest.TestCase):
    def test_template_falls_back_to_cli_user_flow_suite(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"tests").mkdir()
            (root/"tests/test_cli_e2e.py").write_text("test",encoding="utf-8")
            command=resolve_command(root)
            self.assertIn("test_cli_e2e.py",command)

    def test_browser_project_uses_playwright_when_configured(self):
        with tempfile.TemporaryDirectory() as tmp:
            root=Path(tmp)
            (root/"playwright.config.ts").write_text("export default {}",encoding="utf-8")
            command=resolve_command(root)
            self.assertEqual(command[:3],["npx","playwright","test"])
            self.assertIn("html",command[-1])

    def test_missing_e2e_suite_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            self.assertIsNone(resolve_command(tmp))

if __name__=="__main__":
    unittest.main()

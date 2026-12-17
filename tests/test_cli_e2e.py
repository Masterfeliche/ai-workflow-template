import shutil
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]

class WorkflowCliE2ETests(unittest.TestCase):
    def run_cli(self, workspace, *args):
        return subprocess.run([sys.executable, "scripts/ai-feature.py", *args],
                              cwd=workspace, capture_output=True, text=True)

    def test_start_status_reset_user_flow(self):
        with tempfile.TemporaryDirectory() as tmp:
            workspace=Path(tmp)
            (workspace/"scripts").mkdir()
            (workspace/"docs/features/template").mkdir(parents=True)
            for source,dest in [
                (ROOT/"scripts/ai-feature.py",workspace/"scripts/ai-feature.py"),
                (ROOT/"scripts/verification_gates.py",workspace/"scripts/verification_gates.py"),
                (ROOT/".ai-workflow.yaml",workspace/".ai-workflow.yaml"),
                (ROOT/"docs/features/template/LEAN.md",workspace/"docs/features/template/LEAN.md")]:
                shutil.copy(source,dest)
            subprocess.run(["git","init"],cwd=workspace,check=True,capture_output=True)
            subprocess.run(["git","config","user.name","Workflow E2E"],cwd=workspace,check=True)
            subprocess.run(["git","config","user.email","workflow-e2e@example.test"],cwd=workspace,check=True)
            (workspace/"seed.txt").write_text("seed\n",encoding="utf-8")
            subprocess.run(["git","add","."],cwd=workspace,check=True)
            subprocess.run(["git","commit","-m","chore: seed test workspace"],cwd=workspace,check=True,capture_output=True)
            started=self.run_cli(workspace,"start","E2E-001","--tier","normal")
            self.assertEqual(started.returncode,0,started.stderr)
            status=self.run_cli(workspace,"status")
            self.assertEqual(status.returncode,0,status.stderr)
            self.assertIn("Phase:                 analysis",status.stdout)
            self.assertIn("plan",status.stdout)
            reset=self.run_cli(workspace,"reset")
            self.assertEqual(reset.returncode,0,reset.stderr)

if __name__=="__main__":
    unittest.main()

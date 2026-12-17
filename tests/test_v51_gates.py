import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"scripts"))
import verification_gates as gates

class V51GateTests(unittest.TestCase):
    def test_builder_and_reviewer_sessions_are_distinct(self):
        state={}
        builder=gates.register_session(state,"builder","anthropic","claude-sonnet-4-5",
                                       "builder-1","claude_session_start","startup")
        reviewer=gates.register_session(state,"reviewer","anthropic","claude-sonnet-4-5",
                                        "reviewer-1","claude_session_start","startup")
        self.assertNotEqual(builder["session_id"],reviewer["session_id"])

    def test_haiku_cannot_be_registered_as_reviewer(self):
        with self.assertRaises(ValueError):
            gates.register_session({},"reviewer","anthropic","haiku","reviewer-1")

    def test_correction_requires_a_pre_fix_commit(self):
        state={}
        with self.assertRaises(ValueError):
            gates.record_correction(state,"wrong amount",None)
        record=gates.record_correction(state,"wrong amount","abc1234")
        self.assertEqual(record["id"],"C-001")
        self.assertEqual(record["base_revision"],"abc1234")

    def test_normal_learning_skips_without_corrections(self):
        self.assertEqual(gates.validate_learning("T-1",{},{},"."),[])

    def test_config_contract_is_fail_closed(self):
        config={"version":"5.1.0",
          "workflow":{"phases":["analysis","plan","execute","verify","learn","final"],
            "phases_high":["analysis","design","plan","execute","verify","learn","final"],
            "human_gates_normal":["plan"],
            "human_gates_high":["analysis","design","plan","execute","verify"]},
          "checks":{"enabled":True,"subtask_commands":["tests"],"verify_commands":["tests"],"e2e_commands":["e2e"]},
          "verification":{"feature_map":"docs/FEATURE_MAP.md","manifest":"docs/{{ticket_id}}.json",
            "artifacts_dir":"artifacts","require_e2e":True},
          "learning":{"manifest":"docs/{{ticket_id}}-learn.json"}}
        self.assertEqual(gates.validate_v51_config(config),[])
        config["checks"]["enabled"]=False
        self.assertTrue(gates.validate_v51_config(config))

    def test_missing_verification_manifest_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            errors=gates.validate_verification("T-1",{},{"verification":{"manifest":"docs/{{ticket_id}}/verification.json"}},tmp)
            self.assertTrue(errors)
            self.assertIn("Missing or unsafe artifact",errors[0])

    def test_unsafe_artifact_path_is_rejected(self):
        with tempfile.TemporaryDirectory() as tmp:
            outside=Path(tmp).parent/"outside-v51-test.txt"
            outside.write_text("not allowed",encoding="utf-8")
            self.assertIsNone(gates.safe_file(tmp,"../outside-v51-test.txt"))

    def test_run_commands_persists_verify_and_e2e_logs(self):
        with tempfile.TemporaryDirectory() as tmp:
            config={"checks":{"enabled":True,"verify_commands":["python -c \"print('verify')\""],
                              "e2e_commands":["python -c \"print('e2e')\""]},
                    "verification":{"require_e2e":True,"artifacts_dir":"artifacts/verification"}}
            errors,paths=gates.run_configured_commands("verify_commands",config,"T-2",tmp)
            self.assertEqual(errors,[])
            self.assertEqual(len(paths),2)
            self.assertTrue(all((Path(tmp)/item).is_file() for item in paths))

    def test_normal_gates_may_keep_human_verify(self):
        config=self.v51_config()
        for gates_normal in (["plan"],["plan","verify"]):
            config["workflow"]["human_gates_normal"]=gates_normal
            self.assertEqual(gates.validate_v51_config(config),[])
        config["workflow"]["human_gates_normal"]=["verify"]
        self.assertTrue(gates.validate_v51_config(config))

    def test_complete_manifest_passes_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root,state,config=self.verified_workspace(Path(tmp))
            self.assertEqual(gates.validate_verification("T-1",state,config,root),[])

    def test_uncommitted_change_blocks_verification(self):
        with tempfile.TemporaryDirectory() as tmp:
            root,state,config=self.verified_workspace(Path(tmp))
            (root/"app.txt").write_text("changed after review\n",encoding="utf-8")
            errors=gates.validate_verification("T-1",state,config,root)
            self.assertTrue(any("Working tree must be clean" in e for e in errors),errors)

    def test_builder_model_allow_list_is_configurable(self):
        with tempfile.TemporaryDirectory() as tmp:
            root,state,config=self.verified_workspace(Path(tmp))
            config["verification"]["normal_builder_models"]=["opus"]
            errors=gates.validate_verification("T-1",state,config,root)
            self.assertTrue(any("Builder model" in e for e in errors),errors)
            config["verification"]["normal_builder_models"]=["opus","sonnet"]
            self.assertEqual(gates.validate_verification("T-1",state,config,root),[])

    # --- fixtures ---

    def v51_config(self):
        return {"version":"5.1.0",
          "workflow":{"phases":["analysis","plan","execute","verify","learn","final"],
            "phases_high":["analysis","design","plan","execute","verify","learn","final"],
            "human_gates_normal":["plan","verify"],
            "human_gates_high":["analysis","design","plan","execute","verify"]},
          "checks":{"enabled":True,"subtask_commands":["tests"],"verify_commands":["tests"],"e2e_commands":["e2e"]},
          "verification":{"feature_map":"docs/FEATURE_MAP.md","manifest":"docs/{{ticket_id}}.json",
            "artifacts_dir":"artifacts","require_e2e":True},
          "learning":{"manifest":"docs/{{ticket_id}}-learn.json"}}

    def verified_workspace(self,root):
        def git(*args):
            return subprocess.run(["git",*args],cwd=root,check=True,capture_output=True,text=True).stdout.strip()
        def write(rel,text):
            path=root/rel; path.parent.mkdir(parents=True,exist_ok=True); path.write_text(text,encoding="utf-8")
        git("init"); git("config","user.name","Gate Test"); git("config","user.email","gate@example.test")
        write(".gitignore","artifacts/\ndocs/features/*/verification.json\n")
        write("app.txt","v1\n")
        git("add","."); git("commit","-m","chore: base")
        base=git("rev-parse","HEAD")
        write("app.txt","v2\n")
        write("docs/features/T-1/README.md","**Risk Tier:** normal\n")
        write("docs/FEATURE_MAP.md","## FM-001 — Primary journey\n")
        git("add","."); git("commit","-m","feat: change")
        current=git("rev-parse","HEAD")
        config={"checks":{"enabled":True,"verify_commands":["git --version"],"e2e_commands":["git --version"]},
                "verification":{"manifest":"docs/features/{{ticket_id}}/verification.json",
                                "feature_map":"docs/FEATURE_MAP.md","artifacts_dir":"artifacts/verification",
                                "require_e2e":True}}
        failures,logs=gates.run_configured_commands("verify_commands",config,"T-1",root)
        self.assertEqual(failures,[])
        state={"ticket_base_revision":base,"verification_run":{"revision":current,"log_paths":logs}}
        gates.register_session(state,"builder","anthropic","claude-sonnet-5-5","builder-1","claude_session_start","startup")
        gates.register_session(state,"reviewer","anthropic","claude-sonnet-5-5","reviewer-1","claude_session_start","startup")
        write("artifacts/verification/T-1/user-flow.log","journey passed\n")
        diff=gates.diff_hash(root,base)
        write("artifacts/reviews/T-1/review.md",f"Verdict: approved\nHEAD {current}\nDiff {diff}\nSession reviewer-1\n")
        manifest={"schema_version":1,"ticket_id":"T-1","reviewed_revision":current,"diff_sha256":diff,
          "review_mode":"fresh_session","verdict":"approved","review_artifact":"artifacts/reviews/T-1/review.md",
          "reviewer":{"session_id":"reviewer-1","provider":"anthropic","model":"claude-sonnet-5-5","verdict":"approved"},
          "command_logs":[{"stage":stage,"path":path,"sha256":gates.sha256(root/path)}
                          for stage,path in zip(("verify","e2e"),logs)],
          "feature_map_ids":["FM-001"],
          "user_evidence":[{"kind":"e2e","path":"artifacts/verification/T-1/user-flow.log",
            "sha256":gates.sha256(root/"artifacts/verification/T-1/user-flow.log"),
            "feature_map_id":"FM-001","result":"passed"}]}
        write("docs/features/T-1/verification.json",json.dumps(manifest))
        return root,state,config

if __name__=="__main__":
    unittest.main()

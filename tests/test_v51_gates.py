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

if __name__=="__main__":
    unittest.main()

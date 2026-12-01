"""Synthetic decision tests; no engineering standard is asserted."""
import copy
import hashlib
import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "scripts"))
from review_engine import evaluate_numeric, screening_to_decision, summarize
from review_trust import canonical_hash


def ev(kind):
    return {"kind": kind, "artifact_id": "synthetic", "artifact_sha256": "a"*64,
            "locator": "object-1", "method": "synthetic fixture"}


class TestDecisionEngine(unittest.TestCase):
    def setUp(self):
        approval = {"review_status": "approved", "reviewer": "synthetic",
                    "review_id": "test-only"}
        self.rule = dict(approval, rule_id="SYNTHETIC-1", revision="1",
                         quantity="synthetic_width", unit="mm", operator="ge",
                         limit="900", source={"standard": "SYNTHETIC",
                         "edition": "1", "clause": "fixture",
                         "locator": "fixture:1", "artifact_sha256": "b"*64})
        self.fact = dict(approval, rule_id="SYNTHETIC-1", rule_revision="1",
                         quantity="synthetic_width", unit="mm", applicable=True,
                         lower="900", upper="900",
                         applicability_evidence=ev("applicability"),
                         measurement_evidence=ev("measurement"))
        self.gates = {"input_complete": True, "scope_complete": True}

    def state(self):
        return evaluate_numeric(self.rule, self.fact, self.gates)["status"]

    def test_inclusive_lower_limit(self):
        self.assertEqual(self.state(), "COMPLIANT")

    def test_definite_failure(self):
        self.fact.update(lower="899.9", upper="899.99")
        self.assertEqual(self.state(), "NONCOMPLIANT")

    def test_overlap(self):
        self.fact.update(lower="899.9", upper="900")
        self.assertEqual(self.state(), "UNKNOWN")

    def test_upper_limit(self):
        self.rule["operator"] = "le"
        self.assertEqual(self.state(), "COMPLIANT")
        self.fact.update(lower="901", upper="902")
        self.assertEqual(self.state(), "NONCOMPLIANT")

    def test_missing_rule_approval(self):
        self.rule.pop("reviewer")
        self.assertEqual(self.state(), "UNKNOWN")

    def test_missing_rule_provenance(self):
        self.rule["source"]["artifact_sha256"] = ""
        self.assertEqual(self.state(), "UNKNOWN")

    def test_missing_fact_approval(self):
        self.fact["review_status"] = "pending"
        self.assertEqual(self.state(), "UNKNOWN")

    def test_wrong_revision(self):
        self.fact["rule_revision"] = "2"
        self.assertEqual(self.state(), "UNKNOWN")

    def test_wrong_quantity(self):
        self.fact["quantity"] = "door_nominal_width"
        self.assertEqual(self.state(), "UNKNOWN")

    def test_wrong_unit(self):
        self.fact["unit"] = "m"
        self.assertEqual(self.state(), "UNKNOWN")

    def test_incomplete_gate_blocks_failure_too(self):
        self.fact.update(lower="800", upper="800")
        self.gates["scope_complete"] = False
        self.assertEqual(self.state(), "UNKNOWN")

    def test_non_boolean_gate(self):
        self.gates["input_complete"] = "true"
        self.assertEqual(self.state(), "UNKNOWN")

    def test_reviewed_not_applicable(self):
        self.fact["applicable"] = False
        self.fact.pop("measurement_evidence")
        self.assertEqual(self.state(), "NOT_APPLICABLE")

    def test_unresolved_applicability(self):
        self.fact["applicable"] = None
        self.assertEqual(self.state(), "UNKNOWN")

    def test_exclusion_without_evidence(self):
        self.fact["applicable"] = False
        self.fact.pop("applicability_evidence")
        self.assertEqual(self.state(), "UNKNOWN")

    def test_missing_measurement(self):
        self.fact.pop("measurement_evidence")
        self.assertEqual(self.state(), "UNKNOWN")

    def test_bad_decimal_inputs(self):
        for bad in ("NaN", "Infinity", "", True, 900, "abc"):
            with self.subTest(bad=bad):
                self.fact["lower"] = bad
                self.assertEqual(self.state(), "UNKNOWN")

    def test_inverted_interval(self):
        self.fact.update(lower="901", upper="900")
        self.assertEqual(self.state(), "UNKNOWN")

    def test_unknown_operator(self):
        self.rule["operator"] = "gt"
        self.assertEqual(self.state(), "UNKNOWN")

    def test_legacy_screening_cannot_certify(self):
        for flag in ("FLAG", "NO_FLAG", "UNKNOWN"):
            d = screening_to_decision({"passed": True, "screening_status": flag})
            self.assertEqual(d["status"], "UNKNOWN")
            self.assertEqual(d["screening_status"], flag)

    def test_coverage_includes_skipped(self):
        r = summarize(["a", "b", "c"], {"a": {"status": "COMPLIANT"},
                                       "b": {"status": "UNKNOWN"}})
        self.assertEqual(r["missing_ids"], ["c"])
        self.assertAlmostEqual(r["execution_coverage"], 2/3)
        self.assertAlmostEqual(r["resolution_coverage"], 1/3)
        self.assertEqual(r["project_compliance"], "NOT_ASSESSED")

    def test_empty_plan_is_not_full_coverage(self):
        self.assertIsNone(summarize([], {})["execution_coverage"])

    def test_invalid_plan(self):
        for plan, decisions in [(["a","a"], {}), (["a"], {"b": {}}),
                                (["a"], {"a": {"status":"PASS"}})]:
            with self.assertRaises(ValueError):
                summarize(plan, decisions)

    def test_cli_end_to_end(self):
        data = {"plan": ["r1", "r2", "r3"],
                "items": {"r1": {"mode":"reviewed_numeric", "rule":self.rule,
                                  "fact":self.fact, "gates":self.gates},
                          "r2": {"mode":"screening", "payload":{"passed":True}}}}
        with tempfile.TemporaryDirectory() as tmp:
            f = Path(tmp) / "review.json"
            f.write_text(json.dumps(data), encoding="utf-8")
            root = Path(tmp)
            artifact = root / "fixture.txt"
            artifact.write_bytes(b"synthetic fixture")
            digest = hashlib.sha256(artifact.read_bytes()).hexdigest()
            self.rule["source"].update(artifact_id="synthetic", artifact_sha256=digest)
            for k in ("applicability_evidence", "measurement_evidence"):
                self.fact[k]["artifact_sha256"] = digest
            f.write_text(json.dumps(data), encoding="utf-8")
            manifest = root / "trusted.json"
            manifest.write_text(json.dumps({
                "plan_sha256": canonical_hash(data["plan"]),
                "approvals": {"r1": canonical_hash(data["items"]["r1"])},
                "artifacts": {"synthetic": "fixture.txt"}}), encoding="utf-8")
            cmd = [sys.executable, str(ROOT/"scripts"/"review_cli.py"), str(f)]
            untrusted = subprocess.run(cmd, capture_output=True, text=True, timeout=20)
            self.assertEqual(json.loads(untrusted.stdout)["decisions"]["r1"]["status"], "UNKNOWN")
            p = subprocess.run(cmd + ["--trusted-manifest", str(manifest)],
                               capture_output=True, text=True, timeout=20)
            self.assertEqual(p.returncode, 0, p.stderr)
            report = json.loads(p.stdout)
            self.assertEqual(report["decisions"]["r1"]["status"], "COMPLIANT")
            self.assertEqual(report["decisions"]["r2"]["status"], "UNKNOWN")
            self.assertEqual(report["coverage"]["not_executed"], 1)

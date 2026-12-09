"""Synthetic scorer checks, not field validation."""
import copy
import sys
import unittest
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"benchmarks"/"field_acceptance"))
from score import score,digest,ARMS,FROZEN_ENGINE,TOOL_ARMS

def fixture():
    shared={"model_id":"synthetic-model","input_manifest_sha256":"a"*64,
            "common_task_sha256":"b"*64,"budget_seconds":120}
    protocol={**shared,"case_id":"synthetic","dataset_kind":"development","engine_commit":FROZEN_ENGINE}
    runs={}
    for arm,tools in ARMS.items():
        predictions=[{"id":"p1","finding":"Synthetic finding","locator":"L1","cited_rule":True}]
        runs[arm]={**shared,"tools":tools,"completed":True,"elapsed_seconds":20,
                   "review_minutes":5,"predictions":predictions,
                   "predictions_sha256":digest(predictions),
                   "adjudications":{"p1":{"status":"reference_match","target_id":"r1",
                                          "evidence":"synthetic","citation":"correct"}}}
    return {"protocol":protocol,"reference":[{"id":"r1","status":"confirmed","evidence":"synthetic"},
                {"id":"r2","status":"confirmed","evidence":"synthetic"},
                {"id":"r3","status":"unresolved","evidence":"synthetic"}],
            "novel":[{"id":"n1","status":"confirmed","evidence":"synthetic"}],"runs":runs}

def add(run,pid,status,target=None):
    run["predictions"].append({"id":pid,"finding":"Synthetic finding","locator":"L2","cited_rule":False})
    run["predictions_sha256"]=digest(run["predictions"])
    run["adjudications"][pid]={"status":status,"target_id":target,"evidence":"synthetic","citation":"not_cited"}

class TestFieldAcceptance(unittest.TestCase):
    def test_reference_recall(self):
        result=score(fixture())
        self.assertEqual(result["arms"]["A"]["reference_recall"],.5)
        self.assertEqual(result["unresolved_reference_count"],1)
        self.assertFalse(result["independence_verified_by_program"])

    def test_new_discovery_not_reference_denominator(self):
        b=fixture()
        add(b["runs"]["D"],"p2","novel_confirmed","n1")
        result=score(b)
        self.assertEqual(result["arms"]["D"]["reference_recall"],.5)
        self.assertEqual(result["comparisons"]["D_vs_C"]["unique_confirmed_delta"],1)

    def test_duplicate_not_rewarded(self):
        b=fixture()
        add(b["runs"]["D"],"p2","reference_match","r1")
        r=score(b)["arms"]["D"]
        self.assertEqual(r["duplicate_findings"],1)
        self.assertEqual(r["verified_unique_yield"],.5)

    def test_unknown_not_silently_true_or_false(self):
        b=fixture()
        add(b["runs"]["D"],"p2","unresolved","r3")
        r=score(b)["arms"]["D"]
        self.assertEqual(r["verified_unique_yield"],.5)
        self.assertEqual(r["potential_unique_precision_upper_bound"],1)
        self.assertEqual(r["false_findings"],0)

    def test_missing_adjudication_rejected(self):
        b=fixture()
        b["runs"]["D"]["adjudications"]={}
        with self.assertRaises(ValueError):
            score(b)

    def test_submission_change_rejected(self):
        b=fixture()
        b["runs"]["D"]["predictions"][0]["finding"]="Changed"
        with self.assertRaises(ValueError):
            score(b)

    def test_wrong_model_rejected(self):
        b=fixture()
        b["runs"]["D"]["model_id"]="other"
        with self.assertRaises(ValueError):
            score(b)

    def test_unconfirmed_reference_match_rejected(self):
        b=fixture()
        b["runs"]["D"]["adjudications"]["p1"]["target_id"]="r3"
        with self.assertRaises(ValueError):
            score(b)

    def test_no_findings_not_perfect_precision(self):
        b=fixture()
        b["runs"]["D"]["predictions"]=[]
        b["runs"]["D"]["predictions_sha256"]=digest([])
        b["runs"]["D"]["adjudications"]={}
        r=score(b)["arms"]["D"]
        self.assertIsNone(r["adjudicated_unique_precision"])
        self.assertEqual(r["reference_recall"],0)

    def test_budget_exceeded_rejected(self):
        b=fixture()
        b["runs"]["D"]["elapsed_seconds"]=121
        with self.assertRaises(ValueError):
            score(b)

    def test_tool_ablation_requires_frozen_hash_and_independent_locators(self):
        b = fixture()
        b["protocol"].update(version=2, reference_sha256=digest(b["reference"]))
        seed = b["runs"]["A"]
        b["runs"] = {arm: {**copy.deepcopy(seed), "tools": tools} for arm, tools in TOOL_ARMS.items()}
        with self.assertRaises(ValueError):
            score(b)
        with self.assertRaises(ValueError):
            score(b, FROZEN_ENGINE)
        for arm, run in b["runs"].items():
            run["adjudications"]["p1"]["locator_reproduced"] = arm != "A"
        result = score(b, FROZEN_ENGINE)
        self.assertEqual(result["arms"]["A"]["evidence_traceable_fraction"], 0)
        self.assertEqual(result["arms"]["E"]["evidence_traceable_fraction"], 1)
        self.assertEqual(result["arms"]["C"]["reference_miss_rate"], 0.5)
        b["reference"].pop()
        with self.assertRaises(ValueError):
            score(b, FROZEN_ENGINE)

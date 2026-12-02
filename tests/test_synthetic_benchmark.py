"""Test the benchmark itself so metrics cannot silently hide unknown misses."""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]/"benchmarks"))
from run_synthetic import metrics, violations


class TestBenchmarkMetrics(unittest.TestCase):
    def test_unknown_is_miss(self):
        r = metrics([{"id":"a","expected":"FLAG","actual":"UNKNOWN"},
                     {"id":"b","expected":"FLAG","actual":"FLAG"},
                     {"id":"c","expected":"NO_FLAG","actual":"FLAG"},
                     {"id":"d","expected":"NO_FLAG","actual":"UNKNOWN"}])
        self.assertEqual((r["tp"],r["fp"],r["fn"],r["tn"]),(1,1,1,0))
        self.assertEqual(r["recall_including_unknown_misses"],0.5)
        self.assertEqual(r["precision_on_labeled_positive_negative"],0.5)

    def test_known_gap_cannot_hide_error(self):
        r = {"cases":[{"id":"a","expected":"FLAG","actual":"ERROR","known_gap":True}]}
        self.assertEqual(violations(r),["a"])

    def test_supported_miss_fails_gate(self):
        r = {"cases":[{"id":"a","expected":"FLAG","actual":"UNKNOWN","known_gap":False}]}
        self.assertEqual(violations(r),["a"])

    def test_known_gap_reported_but_not_blocking(self):
        r = {"cases":[{"id":"a","expected":"FLAG","actual":"UNKNOWN","known_gap":True}]}
        self.assertEqual(violations(r),[])
        self.assertEqual(metrics(r["cases"])["miss_ids"],["a"])

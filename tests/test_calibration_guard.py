"""回归：未验证状态、版本丢失、表号混淆不得通过引用门禁。"""
import unittest
from evaluate_calibration import build_rule_index, lookup, is_verified


def rule(standard="GB 50016-2014（2018年版）", clause="表 3.7.4",
         status="verified", version=None):
    return {"standard": standard, "clause": clause, "status": status,
            "version": standard if version is None else version}


class TestCalibrationGuard(unittest.TestCase):
    def test_status_strict(self):
        self.assertTrue(is_verified("verified"))
        for status in ("unverified", "not_verified", "verification_pending",
                       "pending", True, None, "通过"):
            with self.subTest(status=status):
                self.assertFalse(is_verified(status))

    def test_exact_normalization(self):
        index = build_rule_index([rule()])
        self.assertEqual(lookup(index, "GB50016-2014(2018年版)", "表3.7.4"),
                         (True, True))

    def test_revision_not_erased(self):
        index = build_rule_index([rule()])
        self.assertEqual(lookup(index, "GB 50016-2014", "表3.7.4"),
                         (False, False))

    def test_table_not_article(self):
        index = build_rule_index([rule()])
        self.assertEqual(lookup(index, rule()["standard"], "§3.7.4"),
                         (False, False))

    def test_subclause_not_parent(self):
        index = build_rule_index([rule(clause="§3.7.4（1）")])
        self.assertEqual(lookup(index, rule()["standard"], "§3.7.4"),
                         (False, False))

    def test_pending_hit_not_eligible(self):
        r = rule(status="pending")
        self.assertEqual(lookup(build_rule_index([r]), r["standard"], r["clause"]),
                         (True, False))

    def test_version_conflict(self):
        r = rule(version="GB 50016-2014")
        self.assertEqual(lookup(build_rule_index([r]), r["standard"], r["clause"]),
                         (True, False))

    def test_missing_version(self):
        r = rule()
        del r["version"]
        self.assertEqual(lookup(build_rule_index([r]), r["standard"], r["clause"]),
                         (True, False))

    def test_missing_year(self):
        r = rule(standard="GB 50016")
        self.assertEqual(lookup(build_rule_index([r]), r["standard"], r["clause"]),
                         (True, False))

    def test_duplicate_never_upgrades(self):
        r = rule()
        for entries in ([r, rule(status="pending")], [r, r]):
            self.assertEqual(lookup(build_rule_index(entries), r["standard"], r["clause"]),
                             (True, False))


if __name__ == "__main__":
    unittest.main()

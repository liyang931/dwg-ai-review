"""Explicit standard identity is never silently substituted by BM25."""
import json
import subprocess
import sys
import unittest
from pathlib import Path

ROOT=Path(__file__).resolve().parents[1]
sys.path.insert(0,str(ROOT/"rules"))
from retrieve import exact_lookup, is_identity_query

class TestRuleIdentitySearch(unittest.TestCase):
    def setUp(self):
        self.rules=[{"rule_id":"T-001","standard":"GB 55037-2022","clause":"§7.1.11(3)"},
                    {"rule_id":"T-002","standard":"GB 55037-2022","clause":"表 7.1.11"},
                    {"rule_id":"T-003","standard":"GB 55037-2021","clause":"§7.1.11(3)"}]

    def test_chinese_subclause_exact(self):
        self.assertEqual(exact_lookup(self.rules,"GB 55037-2022 第7.1.11条第3款"),self.rules[:1])

    def test_edition_never_substituted(self):
        self.assertEqual(exact_lookup(self.rules,"GB 55037-2020 第7.1.11条第3款"),[])

    def test_parent_not_subclause_or_table(self):
        self.assertEqual(exact_lookup(self.rules,"GB 55037-2022 第7.1.11条"),[])

    def test_table_not_article(self):
        self.assertEqual(exact_lookup(self.rules,"GB 55037-2022 表7.1.11"),self.rules[1:2])

    def test_explicit_query_with_extra_text_stays_exact_only(self):
        self.assertTrue(is_identity_query("GB 55037-2022 第7.1.11条 第3款 解释"))

    def test_cli_missing_exact(self):
        for query in ("GB 55037-2022 第2.2.5条","GB 55037-2022 第7.1.11条第3款"):
            p=subprocess.run([sys.executable,str(ROOT/"rules"/"retrieve.py"),"--json",query],
                             stdin=subprocess.DEVNULL,capture_output=True,encoding="utf-8",timeout=30)
            self.assertEqual(p.returncode,1,p.stderr)
            self.assertEqual(json.loads(p.stdout),{"status":"NO_EXACT_MATCH","candidates":[]})

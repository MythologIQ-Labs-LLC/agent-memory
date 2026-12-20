"""Synthetic challenge only. No accepted benchmark labels or predictions."""
from __future__ import annotations

import json
import os
import tempfile
import unittest
from pathlib import Path

from reference import proposition_semantics_canonical_evaluator as canonical
from reference import proposition_semantics_lexical_review as lexical

CHALLENGE = json.loads((Path(__file__).resolve().parents[1] /
    "testdata/semantic_review/independent_597_challenges_v1.json").read_text())


def cases():
    gold, predictions = [], {}
    for case in CHALLENGE["pair_cases"]:
        triple = dict(zip(canonical.FIELDS, case["gold"]))
        triple["polarity"] = case.get("polarity", "affirmed")
        gold.append({"item_id": case["id"], "status": "known", "principal": 0,
                     "propositions": [triple]})
        predictions[case["id"]] = {"status": "known", **dict(zip(canonical.FIELDS, case["prediction"]))}
    return gold, predictions


class NeverLexical:
    def compare(self, *args):
        raise AssertionError("lexical review must not run on an earlier gate")


class StructuralTests(unittest.TestCase):
    def test_structure_and_representation_gates(self):
        gold, predictions = cases()
        case_by_id = {c["id"]: c for c in CHALLENGE["pair_cases"]}
        gold = [g for g in gold if case_by_id[g["item_id"]]["category"] != "lexical_review_required"]
        result = lexical.evaluate(gold, predictions, NeverLexical())
        self.assertEqual(result["canonical_report"], canonical.evaluate(gold, predictions))
        self.assertIsNone(result["semantic_equivalence_conformance"]["score"])
        for row in result["review_items"]:
            case = case_by_id[row["item_id"]]
            self.assertEqual(row["category"], case["category"], case["id"])
            self.assertIsNone(row["semantic_equivalence"])
            self.assertEqual(row["field_evidence"], {})
            if "reason" in case:
                self.assertIn(case["reason"], row["structural_review_reasons"])

    def test_false_known_missing_and_non_known(self):
        gold, predictions = cases()
        gold.extend({"item_id": i, "status": "unknown"} for i in ("unknown", "unknown-observed"))
        predictions["unknown-observed"] = dict(predictions["exact"])
        predictions["exact"] = {"status": "ambiguous"}
        result = lexical.evaluate([g for g in gold if g["item_id"] in
                                   {"unknown", "unknown-observed", "exact"}], predictions, NeverLexical())
        self.assertEqual(result["canonical_report"]["missing_predictions"], ["unknown"])
        self.assertEqual(result["canonical_report"]["observed_predicted_known"], 1)
        self.assertEqual(result["review_category_counts"], {"not_known_known": 2})
        self.assertIsNone(result["semantic_equivalence_conformance"]["score"])

    def test_wrong_archive_fails_closed(self):
        with tempfile.TemporaryDirectory() as tmp:
            p = Path(tmp) / "fake.tar.gz"
            p.write_bytes(b"not a WordNet archive")
            with self.assertRaisesRegex(ValueError, "unverified WordNet"):
                lexical.WordNetEvidence(p)


@unittest.skipUnless(os.environ.get("WORDNET_3_0_ARCHIVE"),
                     "requires locally supplied pinned WordNet 3.0 archive")
class PinnedWordNetChallengeTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.lexicon = lexical.WordNetEvidence(os.environ["WORDNET_3_0_ARCHIVE"])

    def test_label_pairs(self):
        for case in CHALLENGE["label_pairs"]:
            with self.subTest(label=case["gold"], prediction=case["prediction"], field=case["field"]):
                result = self.lexicon.compare(case["gold"], case["prediction"], case["field"])
                self.assertEqual(result["category"], case["category"])
                reverse = self.lexicon.compare(case["prediction"], case["gold"], case["field"])
                self.assertEqual(reverse["category"], case["category"])
                if "shared_exact_senses" in result:
                    self.assertEqual(reverse["shared_exact_senses"], result["shared_exact_senses"])
                    self.assertEqual(reverse["shared_dictionary_roots"], result["shared_dictionary_roots"])

    def test_all_pairs(self):
        gold, predictions = cases()
        result = lexical.evaluate(gold, predictions, self.lexicon)
        self.assertEqual(result["canonical_report"], canonical.evaluate(gold, predictions))
        self.assertIsNone(result["semantic_equivalence_conformance"]["score"])
        for case, row in zip(CHALLENGE["pair_cases"], result["review_items"], strict=True):
            with self.subTest(case=case["id"]):
                self.assertEqual(row["category"], case["category"])
                self.assertIsNone(row["semantic_equivalence"])
                if "field" in case:
                    self.assertEqual(row["field_evidence"][case["field"]]["category"], case["field_category"])
                if "reason" in case:
                    self.assertIn(case["reason"], row["structural_review_reasons"])

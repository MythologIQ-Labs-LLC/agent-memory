"""Independent syntactic conformance rubric falsifiers for #597.

No sample, gold item or interpreter prediction is consulted by these cases.
"""
from __future__ import annotations

import copy
import json
import unittest

import proposition_semantics_canonical_evaluator as E
from run_proposition_semantics_canonical_score import partition


def gold(item_id="g", *, entity="user", prop="preferred tool", value="wooden spoon",
         status="known", polarity="affirmed"):
    return {"item_id": item_id, "status": status,
            "principal": 0 if status == "known" else None,
            "propositions": [{"entity": entity, "property": prop, "value": value, "polarity": polarity}]
            if status == "known" else []}


def prediction(*, entity="user", prop="preferred tool", value="wooden spoon", status="known"):
    return {"status": status, "entity": entity, "property": prop, "value": value}


class CanonicalRubricTests(unittest.TestCase):
    def row(self, expected, actual):
        return E.evaluate([expected], {expected["item_id"]: actual})["items"][0]

    def test_exact_triple_and_representation_equivalence_are_separate(self):
        direct = self.row(gold(), prediction())
        formatted = self.row(gold(), prediction(entity="I", prop="Preferred_Tool", value=" wooden spoon "))
        self.assertTrue(direct["literal_match"])
        self.assertTrue(direct["canonical_match"])
        self.assertFalse(formatted["literal_match"])
        self.assertTrue(formatted["canonical_match"])
        self.assertEqual(formatted["diagnostics"], ["representation_equivalence_only"])

    def test_unicode_canonical_composition_is_representation_equivalent(self):
        row = self.row(gold(value="caf\u00e9"), prediction(value="cafe\u0301"))
        self.assertFalse(row["literal_match"])
        self.assertTrue(row["canonical_match"])

    def test_named_entity_case_and_possessive_are_not_collapsed(self):
        for expected, actual in (("Ada", "ada"), ("my colleague", "speaker")):
            with self.subTest(expected=expected, actual=actual):
                row = self.row(gold(entity=expected), prediction(entity=actual))
                self.assertFalse(row["canonical_match"])
                self.assertIn("entity_semantics_unresolved", row["diagnostics"])

    def test_unapproved_synonym_is_neither_equivalent_nor_structurally_malformed(self):
        row = self.row(gold(prop="owns"), prediction(prop="possesses"))
        self.assertFalse(row["canonical_match"])
        self.assertIn("property_semantics_unresolved", row["diagnostics"])
        self.assertNotIn("malformed_property_candidate", row["diagnostics"])

    def test_inflection_candidate_does_not_prove_equivalence(self):
        row = self.row(gold(prop="collect"), prediction(prop="collects"))
        self.assertFalse(row["canonical_match"])
        self.assertIn("property_morphology_review_candidate", row["diagnostics"])

    def test_marked_numeric_property_and_shifted_value_are_distinct(self):
        row = self.row(gold(prop="have", value="three pencils"), prediction(prop="three", value="pencils"))
        self.assertFalse(row["canonical_match"])
        self.assertIn("malformed_property_candidate", row["diagnostics"])
        self.assertIn("value_prefix_consumed_as_property_candidate", row["diagnostics"])
        self.assertIn("value_truncation_candidate", row["diagnostics"])

    def test_a_function_word_property_is_not_a_synonym(self):
        row = self.row(gold(prop="have", value="red bicycle"),
                       prediction(prop="a", value="red bicycle"))
        self.assertFalse(row["canonical_match"])
        self.assertIn("malformed_property_candidate", row["diagnostics"])

    def test_predicted_value_containment_is_not_automatic_equivalence(self):
        examples = (("red bicycle", "bicycle", "value_truncation_candidate"),
                    ("bicycle", "red bicycle", "value_bleed_candidate"),
                    ("A B", "B A", "value_reordering_candidate"),
                    ("tea tea", "tea", "value_truncation_candidate"))
        for expected, actual, diagnostic in examples:
            with self.subTest(expected=expected, actual=actual):
                row = self.row(gold(value=expected), prediction(value=actual))
                self.assertFalse(row["canonical_match"])
                self.assertIn(diagnostic, row["diagnostics"])

    def test_negation_units_order_and_case_are_preserved(self):
        for expected, actual in (("not available", "available"), ("5 km", "5 m"),
                                 ("US", "us"), ("red  blue", "red blue"),
                                 ("2026-06-01", "2026-06-02"), ("one", "1")):
            with self.subTest(expected=expected, actual=actual):
                self.assertFalse(self.row(gold(value=expected), prediction(value=actual))["canonical_match"])

    def test_request_marker_after_gold_value_is_a_review_candidate(self):
        row = self.row(gold(value="black coffee"), prediction(value="black coffee can you suggest a drink"))
        self.assertFalse(row["canonical_match"])
        self.assertIn("value_bleed_candidate", row["diagnostics"])
        self.assertIn("request_bleed_review_candidate", row["diagnostics"])
        # The complete title may legitimately contain these words. No suffix
        # is excised or flagged when it matches the annotated full value.
        title = "black coffee can you suggest a drink"
        same = self.row(gold(value=title), prediction(value=title))
        self.assertTrue(same["canonical_match"])
        self.assertNotIn("request_bleed_review_candidate", same["diagnostics"])

    def test_nonaffirmed_gold_not_assumed_semantically_equivalent(self):
        row = self.row(gold(polarity="ended"), prediction())
        self.assertTrue(row["canonical_match"])
        self.assertIn("polarity_review_required", row["diagnostics"])

    def test_missing_or_invalid_components_do_not_match_empty(self):
        row = self.row(gold(), prediction(value=""))
        self.assertFalse(row["canonical_match"])
        self.assertIn("malformed_prediction_triple", row["diagnostics"])
        with self.assertRaises(ValueError):
            E.evaluate([gold(prop="")], {"g": prediction()})

    def test_observed_predicted_known_denominator_does_not_drop_false_known(self):
        expected = [gold("exact"), gold("formatted"), gold("false", status="unknown"),
                    gold("missed"), gold("missing")]
        actual = {"exact": prediction(), "formatted": prediction(prop="Preferred_Tool"),
                  "false": prediction(), "missed": prediction(status="ambiguous")}
        report = E.evaluate(expected, actual)
        self.assertEqual(report["observed_predicted_known"], 3)
        self.assertEqual(report["known_known_pairs"], 2)
        self.assertEqual(report["literal_match_count"], 1)
        self.assertEqual(report["canonical_match_count"], 2)
        self.assertAlmostEqual(report["literal_precision_among_observed_predicted_known"], 1 / 3, places=6)
        self.assertAlmostEqual(report["canonical_representation_precision_among_observed_predicted_known"],
                               2 / 3, places=6)
        self.assertEqual(report["missing_predictions"], ["missing"])
        self.assertEqual(report["diagnostic_counts"]["false_known"], 1)
        self.assertIsNone(report["semantic_equivalence_conformance"]["score"])

    def test_invalid_status_and_duplicate_gold_id_fail_closed(self):
        with self.assertRaises(ValueError):
            E.evaluate([gold()], {"g": prediction(status="uncertain")})
        with self.assertRaises(ValueError):
            E.evaluate([gold(), gold()], {"g": prediction()})

    def test_partition_keeps_random_and_strata_separate(self):
        expected = [gold("r"), gold("s1"), gold("s2")]
        sample = [{"item_id": "r", "part": "R"},
                  {"item_id": "s1", "part": "S", "stratum": "a"},
                  {"item_id": "s2", "part": "S", "stratum": "b"}]
        report = partition(expected, sample, {"r": prediction(), "s1": prediction()})
        self.assertEqual(report["random_part_R"]["literal_match_count"], 1)
        self.assertEqual(report["stratified_part_S"]["a"]["literal_match_count"], 1)
        self.assertEqual(report["stratified_part_S"]["b"]["missing_predictions"], ["s2"])
        self.assertEqual(report["all_items_diagnostic_not_population_estimate"]["literal_match_count"], 2)
        with self.assertRaises(ValueError):
            partition(expected, sample[:-1], {})
        with self.assertRaises(ValueError):
            partition(expected, sample, {"extra": prediction()})

    def test_deterministic_and_does_not_mutate_inputs(self):
        expected = [gold()]
        actual = {"g": prediction(prop="Preferred_Tool")}
        baseline = copy.deepcopy((expected, actual))
        one = E.evaluate(expected, actual)
        two = E.evaluate(expected, actual)
        self.assertEqual(json.dumps(one, sort_keys=True), json.dumps(two, sort_keys=True))
        self.assertEqual((expected, actual), baseline)


if __name__ == "__main__":
    unittest.main()

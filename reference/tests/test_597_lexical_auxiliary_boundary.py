"""Independent noun-phrase boundary falsifiers for lexical have/do (#597).

The contract is deliberately syntactic, not an alias table: have/do followed
by a marked noun phrase is a predicate, not an auxiliary before the
predicate. Perfect and emphatic auxiliary constructions remain distinct.
"""
from __future__ import annotations

import unittest

from agentmem_ref.runtime.proposition_semantics import interpret_write


class LexicalAuxiliaryBoundaryTests(unittest.TestCase):
    def assert_slot(self, text: str, prop: str, value: str, entity: str = "speaker"):
        result = interpret_write(text)
        self.assertEqual(result["proposition"],
                         {"status": "known", "entity": entity, "property": prop,
                          "value": value, "basis": "interpreted"})
        self.assertEqual(result["authority_effect"], "none")

    def test_article_is_not_a_property(self):
        self.assert_slot("I have a blue backpack.", "have", "blue backpack")
        self.assert_slot("My sibling has a violin.", "sibling have", "violin")

    def test_numeric_and_spelled_quantity_is_part_of_value(self):
        self.assert_slot("I currently have three bicycles.", "have", "three bicycles")
        self.assert_slot("I have 4 hats.", "have", "4 hats")
        self.assert_slot("I do two chores.", "do", "two chores")

    def test_possessive_and_determiner_are_not_properties(self):
        self.assert_slot("I have my flute.", "have", "my flute")
        self.assert_slot("I do my homework.", "do", "my homework")
        self.assert_slot("I have those tickets.", "have", "those tickets")

    def test_auxiliary_perfect_and_emphasis_still_parse_content_verb(self):
        self.assert_slot("I have repaired the bicycle.", "repair", "bicycle")
        self.assert_slot("I do prefer tea.", "prefer", "tea")
        self.assert_slot("I have had two goldfish.", "have", "two goldfish")

    def test_ended_or_negated_lexical_predicate_does_not_become_affirmed(self):
        for sentence, polarity in (("I used to have a red kite.", "ended"),
                                   ("I no longer have a red kite.", "ended"),
                                   ("I do not have a red kite.", "negated"),
                                   ("I had three bicycles.", "past"),
                                   ("I did my chores.", "past")):
            with self.subTest(text=sentence):
                result = interpret_write(sentence)
                self.assertEqual(result["proposition"]["status"], "unknown")
                self.assertEqual(result["clauses"][0]["property"],
                                 "do" if sentence.startswith("I did") else "have")
                self.assertEqual(result["clauses"][0]["polarity"], polarity)
                self.assertEqual(result["authority_effect"], "none")

    def test_temporal_cue_and_request_boundary_do_not_change_slot(self):
        simple = interpret_write("I currently have a blue backpack.")
        mixed = interpret_write("I currently have a blue backpack, can you recommend a rain cover?")
        self.assertEqual(simple["proposition"], mixed["proposition"])
        self.assert_slot("I currently have a blue backpack, can you recommend a rain cover?",
                         "have", "blue backpack")
        self.assertEqual(mixed["markers"]["aspect"], {"present": ["currently"]})

    def test_quantifier_identity_is_not_synonym_equivalence(self):
        first = interpret_write("I have two pencils.")["proposition"]
        second = interpret_write("I have three pencils.")["proposition"]
        self.assertEqual(first["property"], second["property"])
        self.assertNotEqual(first["value"], second["value"])


if __name__ == "__main__":
    unittest.main()

"""Frozen synthetic controls for #596, explicit discourse-prefaced assertions.

This suite was authored without inspecting #594 gold/sample contents. A known
proposition is still evidence only. A punctuation-separated conversational
opener is not a replacement subject and does not justify guessing missing
subjects, promoting questions, requests, conditionals, or uncertain content.
"""
from __future__ import annotations

import copy
import unittest

from agentmem_ref.runtime import proposition_semantics as ps


# These values are invented controls, not corpus cases or phrase aliases.
POSITIVE_PAIRS = (
    ("Yes, I prefer peppermint tea.", "I prefer peppermint tea."),
    ("Well, my office is upstairs.", "My office is upstairs."),
    ("Okay, we grow basil.", "We grow basil."),
    ("Oh, the trail is muddy.", "The trail is muddy."),
    ("Wow, my printer works reliably.", "My printer works reliably."),
    ("Yeah, okay, I collect stamps.", "I collect stamps."),
    ("Well, I currently work in research.", "I currently work in research."),
)

NO_PROMOTION = (
    "Well, if I prefer peppermint tea.",
    "Well, please list five books.",
    "Well, I prefer peppermint tea?",
    "Well, she enjoys stamp collecting.",
    "Well, I might prefer peppermint tea.",
    "Well, I do not prefer peppermint tea.",
    '"Well, I prefer peppermint tea."',
    "Well, suppose I prefer peppermint tea.",
    "Well, I plan to grow basil.",
    "Thanks, I would prefer peppermint tea.",
    "Well, maybe I prefer peppermint tea.",
    "Well, I prefer peppermint tea because it is hot.",
    "Well I prefer peppermint tea.",
    "Well, I want you to find a book.",
    "Well, I hear they work remotely.",
    "Well, I wish I lived in Ottawa.",
    "Well, I previously preferred peppermint tea.",
    "Well, I wonder where to find the book.",
    "Well, I prefer peppermint tea; I grow basil.",
    "Well, I prefer peppermint tea, can you make a list?",
)


class ExplicitDiscourseRecognitionTests(unittest.TestCase):
    def test_explicit_assertions_match_unprefaced_proposition(self):
        for prefaced, unprefaced in POSITIVE_PAIRS:
            with self.subTest(text=prefaced):
                expected = ps.interpret_write(unprefaced)
                actual = ps.interpret_write(prefaced)
                self.assertEqual(expected["proposition"]["status"], "known")
                self.assertEqual(actual["proposition"], expected["proposition"])
                self.assertEqual(actual["authority_effect"], "none")
                self.assertEqual(actual["cardinality"], expected["cardinality"])
                self.assertEqual(actual["markers"].get("aspect"), expected["markers"].get("aspect"))
                self.assertEqual(actual.get("proposal_ineligible_reasons", []),
                                 expected.get("proposal_ineligible_reasons", []))

    def test_explicit_exclusions_dont_create_unsupported_proposition(self):
        # Last two cases deliberately retain the already-understood second
        # assertion or request handling; the new fallback must not expand scope.
        for text in NO_PROMOTION[:-2]:
            with self.subTest(text=text):
                out = ps.interpret_write(text)
                self.assertNotEqual(out["proposition"]["status"], "known")
                self.assertEqual(out["authority_effect"], "none")
        multiple = ps.interpret_write(NO_PROMOTION[-2])
        expected = ps.interpret_write("I grow basil.")
        self.assertEqual(multiple["proposition"], expected["proposition"])
        request = ps.interpret_write(NO_PROMOTION[-1])
        self.assertNotEqual(request["proposition"]["status"], "known")

    def test_pre_score_review_declines_explicit_negation_inside_fallback(self):
        # Additional independent review controls, before any gold-score read.
        for text in ("Well, I never eat peanuts.", "Well, I have no pets.",
                     "Well, my desk is not blue."):
            with self.subTest(text=text):
                self.assertNotEqual(ps.interpret_write(text)["proposition"]["status"], "known")

    def test_repeatability_and_versioned_persisted_form(self):
        for prefaced, _ in POSITIVE_PAIRS:
            with self.subTest(text=prefaced):
                first = ps.interpret_write(prefaced)
                self.assertEqual(first["proposition"]["status"], "known")
                self.assertEqual(first, ps.interpret_write(prefaced))
                stored = ps.persisted_form(first)
                expanded = ps.expanded_form(copy.deepcopy(stored))
                self.assertEqual(expanded["proposition"], first["proposition"])
                self.assertEqual(expanded["interpreter"], first["interpreter"])
                self.assertEqual(expanded["authority_effect"], "none")


if __name__ == "__main__":
    unittest.main()

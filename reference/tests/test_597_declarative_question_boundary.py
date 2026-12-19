"""Independent grammar falsifiers for declarative-form questions (#597)."""
from __future__ import annotations

import unittest

from agentmem_ref.runtime.proposition_semantics import interpret_write


class DeclarativeQuestionBoundaryTests(unittest.TestCase):
    def test_declarative_question_is_not_affirmed_proposition(self):
        for text in ("I currently live in Halifax?", "My calendar is free next week?",
                     "I prefer green tea, the shop is open next week?",
                     "I currently drive a sedan, is that correct?"):
            with self.subTest(text=text):
                result = interpret_write(text)
                self.assertEqual(result["proposition"]["status"], "unknown")
                self.assertFalse(result.get("clauses"))
                self.assertFalse(result["markers"].get("aspect"))
                self.assertEqual(result["authority_effect"], "none")

    def test_question_in_separate_sentence_not_an_additional_asserted_slot(self):
        base = interpret_write("I currently live in Halifax.")
        mixed = interpret_write("I currently live in Halifax. My calendar is free next week?")
        self.assertEqual(mixed["proposition"], base["proposition"])
        self.assertEqual(mixed["markers"]["aspect"], base["markers"]["aspect"])
        self.assertIn({"cue": "next week", "reason": "question_or_request"},
                      mixed["aspect_scope"]["declined"])

    def test_explicit_request_keeps_asserted_lead_in(self):
        base = interpret_write("I currently prefer black tea.")
        mixed = interpret_write("I currently prefer black tea, can you recommend breakfast next week?")
        self.assertEqual(mixed["proposition"], base["proposition"])
        self.assertEqual(mixed["markers"]["aspect"], base["markers"]["aspect"])

    def test_question_mark_in_quoted_or_parenthesized_literal_is_not_question(self):
        for text in ('I currently prefer "Are we there yet?"',
                     'I currently prefer the title (Are we there yet?)'):
            with self.subTest(text=text):
                result = interpret_write(text)
                self.assertEqual(result["proposition"]["status"], "known")
                self.assertEqual(result["markers"].get("aspect", {}), {"present": ["currently"]})

    def test_coordinated_declarative_question_is_not_two_assertions(self):
        result = interpret_write("I currently live in Halifax and I work at the library?")
        self.assertEqual(result["proposition"]["status"], "unknown")
        self.assertFalse(result.get("clauses"))
        self.assertFalse(result["markers"].get("aspect"))

    def test_literal_question_mark_then_actual_question_is_a_question(self):
        result = interpret_write('I currently prefer "Are we there yet?"?')
        self.assertEqual(result["proposition"]["status"], "unknown")
        self.assertFalse(result.get("clauses"))

if __name__ == "__main__":
    unittest.main()

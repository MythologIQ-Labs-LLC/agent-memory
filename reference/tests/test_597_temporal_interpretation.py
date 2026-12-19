"""#597: request-boundary behavior must preserve scoped temporal evidence."""
from __future__ import annotations

import json
import unittest
from pathlib import Path

from agentmem_ref.runtime.proposition_semantics import interpret_write, persisted_form


class RequestAspectTests(unittest.TestCase):
    def test_relative_continuation_is_not_a_question(self):
        for text, cue in (
            ("I currently work at a bakery, which I used to visit weekly.", "used to"),
            ("I adopted a dog, which I now walk every morning.", "now"),
            ("I currently rent a studio, which we previously used for storage.", "previously"),
        ):
            with self.subTest(text=text):
                out = interpret_write(text)
                self.assertIn({"cue": cue, "reason": "subordinate_clause"},
                              out["aspect_scope"]["declined"])
                self.assertEqual(out["authority_effect"], "none")

    def test_real_which_question_remains_a_question(self):
        out = interpret_write("I currently rent a studio, which should I choose next month?")
        self.assertEqual(out["proposition"]["status"], "known")
        self.assertEqual(out["markers"]["aspect"], {"present": ["currently"]})
        self.assertIn({"cue": "next month", "reason": "question_or_request"},
                      out["aspect_scope"]["declined"])

    def test_question_after_assertion_leaves_principal_scope(self):
        base = interpret_write("I currently work at a bakery.")
        mixed = interpret_write("I currently work at a bakery. Can you recommend a recipe?")
        self.assertEqual(mixed["proposition"], base["proposition"])
        self.assertEqual(mixed["markers"]["aspect"], base["markers"]["aspect"])
        self.assertEqual(mixed["aspect_scope"]["status"], "resolved_principal")
        self.assertNotIn("aspect_scope", persisted_form(mixed))

    def test_distinct_coordinated_past_and_future_should_abstain(self):
        for text in (
            "I used to drive a sedan, and I'm planning to buy a van next year.",
            "I used to work at a cafe, but I'm planning to visit a museum tomorrow.",
        ):
            with self.subTest(text=text):
                out = interpret_write(text)
                self.assertEqual(out["aspect_scope"]["status"], "mixed_regimes")
                self.assertFalse(out.get("markers", {}).get("aspect"))
                self.assertEqual(out["authority_effect"], "none")

    def test_ended_same_slot_does_not_displace_current_principal(self):
        out = interpret_write("I no longer work at the cafe and I currently work at the library.")
        self.assertEqual(out["markers"]["aspect"], {"present": ["currently"]})
        self.assertEqual(out["aspect_scope"]["status"], "resolved_principal")

    def test_past_context_does_not_create_aspect_for_uncued_principal(self):
        out = interpret_write("I enjoy hiking, but I used to live in Boston.")
        self.assertFalse(out.get("markers", {}).get("aspect"))
        self.assertEqual(out["aspect_scope"]["status"], "none")

    def test_v12_frozen_aspect_contract_with_explicit_scope_refinement(self):
        path = (Path(__file__).resolve().parents[1] / "fixtures" / "runtime"
                / "write-temporal-aspect-v1.1-adversarial.json")
        contract = json.loads(path.read_text(encoding="utf-8"))
        for case in contract["cases"]:
            with self.subTest(case=case["id"]):
                out = interpret_write(case["text"])
                expected = case["expect"]
                regimes = sorted(out.get("markers", {}).get("aspect", {}))
                actual_regime = regimes[0] if regimes else "none_unknown"
                self.assertLessEqual(len(regimes), 1)
                self.assertEqual(actual_regime, expected["aspect"])
                # The request is no longer parsed as a second assertion. The
                # surviving known principal has the same temporal evidence.
                status = ("resolved_principal" if case["id"] == "C4-assertion-kept-question-ignored"
                          else expected["status"])
                scope = out["aspect_scope"]
                self.assertEqual(scope["status"], status)
                self.assertEqual([[d["cue"], d["reason"]] for d in scope.get("declined", [])],
                                 expected["declined"])
                self.assertEqual(out["authority_effect"], "none")

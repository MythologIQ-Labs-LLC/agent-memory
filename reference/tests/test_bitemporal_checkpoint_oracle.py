"""#833 first bounded-window diagnostic; no production retrieval behavior change."""
from __future__ import annotations

import tempfile
import unittest
from pathlib import Path

from agentmem_ref.api.surface import AgentMemory
from qualify_bitemporal_checkpoint import Checkpoint, DeclaredWindow, compare_returned, evaluate

START = "2026-01-01T00:00:00Z"
END = "2026-02-01T00:00:00Z"
MID = "2026-01-15T00:00:00Z"


class CheckpointOracleTests(unittest.TestCase):
    def setUp(self):
        self.window = DeclaredWindow(START, END, "2026-01-30T00:00:00Z")
        self.checkpoint = Checkpoint(2, "fixture-substrate", "fixture-governance", frozenset({"a"}))

    def test_late_backdated_observation_is_not_known_at_earlier_checkpoint(self):
        result = evaluate(self.checkpoint, {"a": self.window, "b": self.window}, MID,
                          present_fixture_refs={"a", "b"})
        self.assertEqual(result["matches"], ["a"])
        self.assertEqual(result["status"], "matches")
        self.assertEqual(result["authority_effect"], "none")
        self.assertEqual(compare_returned(result, ["a", "b"]),
                         {"scored": True, "strict_equal": False, "unexpected_count": 1, "missing_count": 0})

    def test_missing_snapshot_is_unknown_not_empty_answer(self):
        result = evaluate(None, {"a": self.window}, MID, present_fixture_refs={"a"})
        self.assertEqual(result["status"], "unknown")
        self.assertFalse(compare_returned(result, [])["scored"])

    def test_missing_or_invalid_window_is_unknown(self):
        for window in (DeclaredWindow(None, END), DeclaredWindow(START, None),
                       DeclaredWindow(END, START), DeclaredWindow("2026-01-01", END)):
            with self.subTest(window=window):
                result = evaluate(self.checkpoint, {"a": window}, MID,
                                  present_fixture_refs={"a"})
                self.assertEqual(result["unknown_validity"], ["a"])
                self.assertFalse(compare_returned(result, [])["scored"])

    def test_time_zone_boundary_and_half_open_interval(self):
        for when, expected in (("2025-12-31T19:00:00-05:00", ["a"]),
                               ("2026-01-31T19:00:00-05:00", [])):
            with self.subTest(when=when):
                result = evaluate(self.checkpoint, {"a": self.window}, when,
                                  present_fixture_refs={"a"})
                self.assertEqual(result["matches"], expected)

    def test_observation_clock_does_not_define_checkpoint_membership(self):
        result = evaluate(self.checkpoint, {"a": self.window}, MID,
                          present_fixture_refs={"a"})
        self.assertEqual(result["matches"], ["a"])
        self.assertEqual(evaluate(self.checkpoint, {"a": self.window}, MID,
                                  present_fixture_refs=set())["matches"], [])

    def test_unzoned_query_is_unknown(self):
        result = evaluate(self.checkpoint, {"a": self.window}, "2026-01-15",
                          present_fixture_refs={"a"})
        self.assertEqual(result["status"], "unknown")


class SQLiteCheckpointFixtureTests(unittest.TestCase):
    def test_public_sqlite_commits_reopen_and_real_checkpoint_membership(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memory.sqlite"
            opened = lambda: AgentMemory.open(path, semantic_retrieval="off", recall_control="off")
            windows, keys = {}, {}

            def commit(memory, key, window):
                result = memory.remember("memory:" + key, "Notebook color observation " + key,
                                         valid_from=window.valid_from, valid_until=window.valid_until,
                                         observed_at=window.observed_at)
                self.assertTrue(result["committed"])
                self.assertTrue(result["receipt"]["receipt_id"])
                keys[key] = result["fact_uuid"]
                windows[result["fact_uuid"]] = window

            def snapshot(memory):
                evidence = memory.runtime.durable_runtime.base.recovery_evidence
                members = frozenset(memory.history("memory:" + key)["history"]["current_fact_uuid"]
                                    for key in keys)
                self.assertEqual(members, frozenset(keys.values()))
                return Checkpoint(evidence.generation, evidence.substrate_digest,
                                  evidence.governance_digest, members)

            with opened() as memory:
                initial = snapshot(memory)
                commit(memory, "blue", DeclaredWindow(START, END, "2026-01-03T00:00:00Z"))
                earlier = snapshot(memory)
            with opened() as memory:
                self.assertEqual(snapshot(memory), earlier)
                commit(memory, "green", DeclaredWindow(START, END, "2026-02-15T00:00:00Z"))
                commit(memory, "yellow", DeclaredWindow(END, "2026-03-01T00:00:00Z",
                                                      "2026-02-02T00:00:00Z"))
                later = snapshot(memory)
            with opened() as memory:
                self.assertEqual(snapshot(memory), later)
                self.assertLess(initial.generation, earlier.generation)
                self.assertLess(earlier.generation, later.generation)
                self.assertNotEqual(earlier.substrate_digest, later.substrate_digest)
                current_refs = memory.recall("Notebook color observation")["returned"]
                self.assertEqual(set(current_refs), set(keys.values()))
                zero = evaluate(initial, windows, MID, present_fixture_refs=current_refs)
                prior = evaluate(earlier, windows, MID, present_fixture_refs=current_refs)
                retrospective = evaluate(later, windows, MID, present_fixture_refs=current_refs)
                self.assertEqual(zero["matches"], [])
                self.assertEqual(prior["matches"], [keys["blue"]])
                self.assertEqual(set(retrospective["matches"]), {keys["blue"], keys["green"]})
                actual = memory.recall("Notebook color observation", temporal_intent={
                    "mode": "as_of", "target_start": MID, "reference_time": "2026-03-01T00:00:00Z"
                })["returned"]
                measured = compare_returned(prior, actual)
                self.assertTrue(measured["scored"])
                self.assertEqual(measured["strict_equal"], set(actual) == {keys["blue"]})
                print("bitemporal diagnostic:", {"initial": initial.generation,
                       "earlier": earlier.generation, "later": later.generation,
                       "earlier_vs_as_of": measured, "later_vs_as_of": compare_returned(retrospective, actual)})


if __name__ == "__main__":
    unittest.main()

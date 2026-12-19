"""#833 ordinary SQLite fixture: timestamp uncertainty and later error correction.

The expected reference cohorts are pre-declared synthetic fixture inputs, not
permissions. No production history interface or authority decision is made.
"""
from __future__ import annotations

import json
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path

from agentmem_ref.api.surface import AgentMemory
from agentmem_ref.memory import procedural_memory as pm
from qualify_bitemporal_checkpoint import (
    Checkpoint, CheckpointCatalog, CheckpointIdentity, DeclaredWindow, compare_returned,
)

JAN = "2026-01-01T00:00:00Z"
FEB = "2026-02-01T00:00:00Z"
MIDJAN = "2026-01-15T00:00:00Z"
MIDMAR = "2026-03-15T00:00:00Z"


class TimestampFixture:
    """Keep only this fixture's own successful public write receipts."""

    def __init__(self, path, testcase):
        self.path = path
        self.testcase = testcase
        self.tenant, self.scope = "tenant:bitemporal-uncertainty", "project:bitemporal-uncertainty"
        self.refs, self.windows, self.current, self.versions = {}, {}, {}, {}
        self.catalog = CheckpointCatalog()
        self.evidence = pm.evidence_for(pm.SkillArtifact(
            skill_id="skill:bitemporal-uncertainty-fixture", version=1,
            purpose="record synthetic notebook correction",
            scope=self.scope, isolation_domain_refs=(self.tenant, self.scope),
            required_isolation_domain_refs=(self.tenant, self.scope),
            procedure_markdown="# verify\nConfirm the synthetic notebook values.",
            provenance_refs=("evidence:bitemporal-uncertainty-fixture",)))

    def open(self):
        return AgentMemory.open(self.path, tenant=self.tenant, scope=self.scope,
                                actor_id="agent:bitemporal-uncertainty",
                                purpose="Synthetic timestamp qualification",
                                semantic_retrieval="off", recall_control="off")

    def record(self, memory, label, key, text, window, *, correction=False):
        declared = dict(valid_from=window.valid_from, valid_until=window.valid_until,
                        observed_at=window.observed_at)
        if correction:
            result = memory.correct("memory:" + key, text, evidence=self.evidence, risk_class="low",
                                    replacement_kind="error_correction", **declared)
        else:
            result = memory.remember("memory:" + key, text, **declared)
        self.testcase.assertTrue(result["committed"], result)
        self.testcase.assertTrue(result["receipt"]["receipt_id"])
        ref = result["fact_uuid"]
        self.testcase.assertNotIn(ref, self.refs.values())
        self.refs[label], self.current[key] = ref, ref
        self.windows[ref] = window
        self.versions[key] = self.versions.get(key, 0) + 1

    def checkpoint(self, memory):
        evidence = memory.runtime.durable_runtime.base.recovery_evidence
        for key, ref in self.current.items():
            history = memory.history("memory:" + key)["history"]
            self.testcase.assertEqual((history["current_fact_uuid"], history["state_version"]),
                                      (ref, self.versions[key]))
        # These references came only from this fixture's write receipts, not
        # a reconstruction of historical membership in a production store.
        return Checkpoint(evidence.generation, evidence.substrate_digest,
                          evidence.governance_digest, frozenset(self.refs.values()))

    def capture(self, memory):
        return self.catalog.record(self.checkpoint(memory), self.windows)

    def cohort(self, labels):
        return frozenset(self.refs[label] for label in labels)

    def assess(self, case, memory, identity, valid_at, labels, expected, query):
        oracle = self.catalog.evaluate_at(identity, valid_at, present_fixture_refs=self.cohort(labels))
        result = memory.recall(query, temporal_intent={
            "mode": "as_of", "target_start": valid_at, "reference_time": MIDMAR,
        })
        actual = result["returned"]
        self.testcase.assertTrue(set(actual).issubset(self.refs.values()))
        self.testcase.assertEqual(oracle["authority_effect"], "none")
        if expected is not None:
            self.testcase.assertEqual(set(oracle["matches"]), self.cohort(expected))
        measured = compare_returned(oracle, actual)
        return {"case": case, "known_generation": identity.generation if identity else None,
                "valid_at": valid_at, "oracle_status": oracle["status"], "oracle_matches": expected,
                "public_as_of_labels": sorted(label for label, ref in self.refs.items() if ref in actual),
                "unknown_validity_labels": sorted(label for label, ref in self.refs.items()
                                                 if ref in oracle["unknown_validity"]), **measured}

    @staticmethod
    def emit(name, identities, rows):
        print("bitemporal uncertainty fixture: " + json.dumps(
              {"fixture": name, "checkpoint_identities": [key.__dict__ for key in identities],
               "rows": rows}, sort_keys=True))


class SQLiteTimestampUncertaintyTests(unittest.TestCase):
    def test_offset_equivalence_and_actually_unavailable_initial_capture(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = TimestampFixture(Path(tmp) / "memory.sqlite", self)
            with f.open() as memory:
                init = f.checkpoint(memory)
                initial_identity = CheckpointIdentity(init.generation, init.substrate_digest, init.governance_digest)
                # The initial identity is real, but its membership is deliberately
                # not captured in the evaluation catalog. Do not substitute empty.
                first_window = DeclaredWindow(JAN, FEB, "2026-01-06T12:00:00Z")
                f.record(memory, "utc", "utc", "Notebook offset marker amber", first_window)
                first_ck = f.checkpoint(memory)
                first = f.capture(memory)
            with f.open() as memory:
                self.assertEqual(f.checkpoint(memory), first_ck)
                second_window = DeclaredWindow("2025-12-31T19:00:00-05:00", "2026-01-31T19:00:00-05:00",
                                               "2026-01-06T07:00:00-05:00")
                self.assertEqual(datetime.fromisoformat(first_window.observed_at).astimezone(timezone.utc),
                                 datetime.fromisoformat(second_window.observed_at).astimezone(timezone.utc))
                f.record(memory, "offset", "offset", "Notebook offset marker mauve", second_window)
                second_ck = f.checkpoint(memory)
                second = f.capture(memory)
            with f.open() as memory:
                self.assertEqual(f.checkpoint(memory), second_ck)
                self.assertLess(first.generation, second.generation)
                cohort = ["utc", "offset"]
                rows = [
                    f.assess("unavailable_real_initial_capture", memory, initial_identity, MIDJAN, cohort,
                             None, "Notebook offset marker"),
                    f.assess("equal_observed_instant_first_commit", memory, first, MIDJAN, cohort,
                             ["utc"], "Notebook offset marker"),
                    f.assess("equal_observed_instant_second_commit", memory, second, MIDJAN, cohort,
                             cohort, "Notebook offset marker"),
                ]
                self.assertEqual(rows[0]["oracle_status"], "unknown")
                self.assertFalse(rows[0]["scored"])
                # Two differently spelled validity windows share both UTC boundaries.
                for target in (JAN, "2025-12-31T19:00:00-05:00"):
                    self.assertEqual(set(f.catalog.evaluate_at(second, target, present_fixture_refs=f.cohort(cohort))["matches"]),
                                     f.cohort(cohort))
                for target in (FEB, "2026-01-31T19:00:00-05:00"):
                    self.assertEqual(f.catalog.evaluate_at(second, target, present_fixture_refs=f.cohort(cohort))["matches"], [])
                f.emit("equivalent_offset_commit_order", [initial_identity, first, second], rows)

    def test_missing_observation_does_not_invent_recorded_time_and_missing_bounds_are_unknown(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = TimestampFixture(Path(tmp) / "memory.sqlite", self)
            with f.open() as memory:
                f.record(memory, "without_observation", "complete", "Apricot yellow ledger", DeclaredWindow(JAN, FEB))
                f.record(memory, "unknown_end", "noend", "Violet ceramic sculpture", DeclaredWindow(JAN, None))
                f.record(memory, "unknown_start", "nostart", "Indigo wooden compass", DeclaredWindow(None, FEB))
                f.record(memory, "unknown_both", "neither", "Copper rectangular box", DeclaredWindow(None, None))
                captured = f.checkpoint(memory)
                key = f.capture(memory)
            with f.open() as memory:
                self.assertEqual(f.checkpoint(memory), captured)
                rows = [f.assess("complete_bounds_missing_observation", memory, key, MIDJAN,
                                 ["without_observation"], ["without_observation"], "Apricot yellow ledger")]
                self.assertIsNone(f.windows[f.refs["without_observation"]].observed_at)
                for label, query in (("unknown_end", "Violet ceramic sculpture"),
                                     ("unknown_start", "Indigo wooden compass"),
                                     ("unknown_both", "Copper rectangular box")):
                    row = f.assess(label, memory, key, MIDJAN, [label], [], query)
                    self.assertEqual((row["oracle_status"], row["unknown_validity_labels"], row["scored"]),
                                     ("unknown", [label], False))
                    rows.append(row)
                mixed = f.catalog.evaluate_at(key, MIDJAN, present_fixture_refs=f.cohort(list(f.refs)))
                self.assertEqual(mixed["status"], "matches_with_unknowns")
                self.assertEqual(set(mixed["unknown_validity"]), f.cohort(["unknown_end", "unknown_start", "unknown_both"]))
                self.assertFalse(compare_returned(mixed, f.cohort(["without_observation"]))["scored"])
                f.emit("missing_observation_and_interval_uncertainty", [key], rows)

    def test_late_error_correction_is_not_a_previously_true_state(self):
        with tempfile.TemporaryDirectory() as tmp:
            f = TimestampFixture(Path(tmp) / "memory.sqlite", self)
            with f.open() as memory:
                f.record(memory, "incorrect", "count", "Notebook source count fourteen",
                         DeclaredWindow(JAN, FEB, "2026-01-02T00:00:00Z"))
                initial = f.checkpoint(memory)
                first = f.capture(memory)
            with f.open() as memory:
                self.assertEqual(f.checkpoint(memory), initial)
                f.record(memory, "corrected", "count", "Notebook source count twenty",
                         DeclaredWindow(JAN, FEB, "2026-03-10T00:00:00Z"), correction=True)
                corrected = f.checkpoint(memory)
                final = f.capture(memory)
            with f.open() as memory:
                self.assertEqual(f.checkpoint(memory), corrected)
                # The fixture author explicitly knows the first declaration was
                # wrong; exclude it from the intended truth cohort. This is not
                # an authorization check or runtime historical reader.
                rows = [
                    f.assess("prior_incorrect_observation_not_historical_truth", memory, first, MIDJAN,
                             ["corrected"], [], "Notebook source count"),
                    f.assess("later_correction_applicable_retrospectively", memory, final, MIDJAN,
                             ["corrected"], ["corrected"], "Notebook source count"),
                ]
                self.assertEqual(rows[0]["oracle_status"], "no_fixture_match")
                self.assertEqual(rows[1]["oracle_status"], "matches")
                for row in rows:
                    self.assertNotIn("incorrect", row["public_as_of_labels"])
                f.emit("late_ordinary_error_correction", [first, final], rows)


if __name__ == "__main__":
    unittest.main()

"""#833 second evaluation tranche: exact captured identity and ordinary state changes."""
from __future__ import annotations

import json
import tempfile
import unittest
from pathlib import Path

from agentmem_ref.api.surface import AgentMemory
from agentmem_ref.memory import procedural_memory as pm
from qualify_bitemporal_checkpoint import (
    Checkpoint, CheckpointCatalog, CheckpointIdentity, DeclaredWindow, compare_returned,
)

JAN = "2026-01-01T00:00:00Z"
FEB = "2026-02-01T00:00:00Z"
MAR = "2026-03-01T00:00:00Z"
APR = "2026-04-01T00:00:00Z"
MIDJAN = "2026-01-15T00:00:00Z"
MIDFEB = "2026-02-15T00:00:00Z"
MIDMAR = "2026-03-15T00:00:00Z"
LATE = "2026-03-10T00:00:00Z"

class CapturedCatalogTests(unittest.TestCase):
    def setUp(self):
        self.catalog = CheckpointCatalog()
        self.c1 = Checkpoint(1, "fixture-substrate-1", "fixture-governance-1", frozenset({"a"}))
        self.c2 = Checkpoint(2, "fixture-substrate-2", "fixture-governance-2", frozenset({"a", "b"}))
        self.windows = {"a": DeclaredWindow(JAN, FEB, LATE), "b": DeclaredWindow(JAN, FEB, LATE)}

    def test_exact_checkpoint_no_fallback_and_same_observation_time(self):
        earlier = self.catalog.record(self.c1, self.windows)
        later = self.catalog.record(self.c2, self.windows)
        self.assertEqual(self.catalog.evaluate_at(earlier, MIDJAN, present_fixture_refs={"a", "b"})["matches"], ["a"])
        self.assertEqual(self.catalog.evaluate_at(later, MIDJAN, present_fixture_refs={"a", "b"})["matches"], ["a", "b"])
        for absent in (None, CheckpointIdentity(3, "absent", "absent"),
                       CheckpointIdentity(1, "different", "fixture-governance-1")):
            result = self.catalog.evaluate_at(absent, MIDJAN, present_fixture_refs={"a", "b"})
            self.assertEqual(result["status"], "unknown")
            self.assertFalse(compare_returned(result, [])["scored"])

    def test_captured_windows_are_immutable_and_future_windows_not_copied(self):
        earlier = self.catalog.record(self.c1, self.windows)
        self.windows["a"] = DeclaredWindow(FEB, MAR)
        self.assertEqual(self.catalog.evaluate_at(earlier, MIDJAN, present_fixture_refs={"a", "b"})["matches"], ["a"])
        with self.assertRaises(ValueError):
            self.catalog.record(self.c1, self.windows)
        # A newly captured checkpoint may contain a new declaration.
        later = self.catalog.record(self.c2, self.windows)
        self.assertEqual(self.catalog.evaluate_at(later, MIDJAN, present_fixture_refs={"a", "b"})["matches"], ["b"])

    def test_capture_order_requires_recording_when_checkpoint_exists(self):
        self.catalog.record(self.c2, self.windows)
        with self.assertRaises(ValueError):
            self.catalog.record(self.c1, self.windows)

    def test_missing_validity_stays_unknown_at_exact_checkpoint(self):
        selected = self.catalog.record(self.c2, {"a": self.windows["a"]})
        outcome = self.catalog.evaluate_at(selected, MIDJAN, present_fixture_refs={"a", "b"})
        self.assertEqual(outcome["unknown_validity"], ["b"])
        self.assertEqual(outcome["status"], "matches_with_unknowns")
        self.assertFalse(compare_returned(outcome, ["a"])["scored"])

    def test_duplicate_identity_idempotent_but_conflicting_generation_refused(self):
        earlier = self.catalog.record(self.c1, self.windows)
        self.assertEqual(self.catalog.record(self.c1, self.windows), earlier)
        with self.assertRaises(ValueError):
            self.catalog.record(Checkpoint(1, "different", "fixture-governance-1", frozenset({"a"})), self.windows)


class StateChangeFixtureTests(unittest.TestCase):
    def test_public_state_changes_and_late_observations_against_exact_checkpoint_matrix(self):
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / "memory.sqlite"
            scope, tenant = "project:bitemporal", "tenant:bitemporal"
            opened = lambda: AgentMemory.open(path, tenant=tenant, actor_id="agent:bitemporal",
                                               scope=scope, purpose="Synthetic temporal qualification",
                                               semantic_retrieval="off", recall_control="off")
            evidence = pm.evidence_for(pm.SkillArtifact(
                skill_id="skill:bitemporal-qualification", version=1, purpose="record a synthetic state change",
                scope=scope, isolation_domain_refs=(tenant, scope), required_isolation_domain_refs=(tenant, scope),
                procedure_markdown="# verify\nConfirm the synthetic notebook state against the fixture.",
                provenance_refs=("evidence:bitemporal-fixture",)))
            catalog = CheckpointCatalog()
            windows, refs, current, versions = {}, {}, {}, {}

            def record(memory, label, key, start, end, observed, *, replacement=None):
                kwargs = dict(valid_from=start, valid_until=end, observed_at=observed)
                if replacement:
                    result = memory.correct("memory:" + key, "Notebook color observation " + label,
                                            evidence=evidence, risk_class="low", replacement_kind=replacement, **kwargs)
                else:
                    result = memory.remember("memory:" + key, "Notebook color observation " + label, **kwargs)
                self.assertTrue(result["committed"], result)
                self.assertTrue(result["receipt"]["receipt_id"])
                ref = result["fact_uuid"]
                self.assertNotIn(ref, refs.values())
                refs[label] = ref
                current[key] = ref
                versions[key] = versions.get(key, 0) + 1
                windows[ref] = DeclaredWindow(start, end, observed)

            def capture(memory):
                recovery = memory.runtime.durable_runtime.base.recovery_evidence
                for key, ref in current.items():
                    history = memory.history("memory:" + key)["history"]
                    self.assertEqual((history["current_fact_uuid"], history["state_version"]),
                                     (ref, versions[key]))
                # Known membership is the ledger of this fixture's own successful
                # writes, not a scan of production history or current candidate list.
                return Checkpoint(recovery.generation, recovery.substrate_digest,
                                  recovery.governance_digest, frozenset(refs.values()))

            with opened() as memory:
                initial_checkpoint = capture(memory)
                initial = catalog.record(initial_checkpoint, windows)
                record(memory, "blue", "primary", JAN, FEB, "2026-01-02T00:00:00Z")
                first_checkpoint = capture(memory)
                first = catalog.record(first_checkpoint, windows)
            with opened() as memory:
                self.assertEqual(capture(memory), first_checkpoint)
                record(memory, "green", "primary", FEB, MAR, LATE, replacement="state_change")
                second_checkpoint = capture(memory)
                second = catalog.record(second_checkpoint, windows)
            with opened() as memory:
                self.assertEqual(capture(memory), second_checkpoint)
                record(memory, "red", "primary", MAR, APR, LATE, replacement="state_change")
                third_checkpoint = capture(memory)
                third = catalog.record(third_checkpoint, windows)
            with opened() as memory:
                self.assertEqual(capture(memory), third_checkpoint)
                # The earlier observed timestamp was recorded after both
                # state changes; it is not evidence of earlier commit membership.
                record(memory, "yellow", "separate", JAN, FEB, "2026-01-05T00:00:00Z")
                final_checkpoint = capture(memory)
                final = catalog.record(final_checkpoint, windows)
            with opened() as memory:
                self.assertEqual(capture(memory), final_checkpoint)
                checkpoints = [initial, first, second, third, final]
                self.assertEqual([item.generation for item in checkpoints], sorted({item.generation for item in checkpoints}))
                universe = frozenset(refs.values())
                recorded_membership = {identity: checkpoint.known_refs for identity, checkpoint in zip(
                    checkpoints, [initial_checkpoint, first_checkpoint, second_checkpoint, third_checkpoint, final_checkpoint]
                )}
                cases = [
                    ("before_fact", initial, MIDJAN, []),
                    ("first_january", first, MIDJAN, ["blue"]),
                    ("known_before_late_change", first, MIDFEB, []),
                    ("after_late_change", second, MIDFEB, ["green"]),
                    ("before_next_record_same_observed_clock", second, MIDMAR, []),
                    ("after_next_record_same_observed_clock", third, MIDMAR, ["red"]),
                    ("before_backdated_observation", third, MIDJAN, ["blue"]),
                    ("after_backdated_observation", final, MIDJAN, ["blue", "yellow"]),
                    ("half_open_boundary", final, FEB, ["green"]),
                    ("missing_checkpoint", None, MIDFEB, None),
                ]
                rows = []
                for case, key, target, wanted in cases:
                    with self.subTest(case=case):
                        expected = catalog.evaluate_at(key, target, present_fixture_refs=universe)
                        result = memory.recall("Notebook color observation", temporal_intent={
                            "mode": "as_of", "target_start": target, "reference_time": APR,
                        })
                        actual = result["returned"]
                        self.assertTrue(set(actual).issubset(universe))
                        self.assertEqual(expected["authority_effect"], "none")
                        if wanted is None:
                            self.assertEqual(expected["status"], "unknown")
                        else:
                            self.assertEqual(set(expected["matches"]), {refs[label] for label in wanted})
                        measured = compare_returned(expected, actual)
                        future_count = known_outside_count = None
                        if measured["scored"]:
                            known_refs = recorded_membership[key]
                            future_count = len(set(actual) - known_refs)
                            known_outside_count = len((set(actual) & known_refs) - set(expected["matches"]))
                            self.assertEqual(measured["unexpected_count"], future_count + known_outside_count)
                        rows.append({"case": case, "known_generation": key.generation if key else None,
                                     "valid_at": target, "oracle_labels": wanted,
                                     "public_as_of_labels": sorted(label for label, ref in refs.items() if ref in actual),
                                     "future_learned_count": future_count,
                                     "known_outside_validity_count": known_outside_count,
                                     **measured})
                print("bitemporal catalog fixture: " + json.dumps(
                    {"checkpoint_identities": [item.__dict__ for item in checkpoints], "rows": rows},
                    sort_keys=True))
                self.assertEqual(sum(row["scored"] for row in rows), 9)
                self.assertEqual(sum(row["scored"] is False for row in rows), 1)


if __name__ == "__main__":
    unittest.main()

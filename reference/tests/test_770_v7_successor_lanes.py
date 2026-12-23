"""#786 erase fix: the two v7 lanes re-frozen under new ids before any score (2026-12-23).

The fix moved runtime/adapter.py, so the sanctioned tool reran the v7 declaration. The lane
change rule forbids editing a scored lane, so each scored predecessor keeps its bytes and the
declaration it was scored under, and a successor differs from it only in lane_id, frozen_on,
the description lead, one added freeze_rationale entry and its declaration_blob pins.
"""
from __future__ import annotations

import importlib.util
import json
import subprocess
import unittest
from pathlib import Path

from agentmem_ref.evaluation.same_harness_lane import validate_lane

ROOT = Path(__file__).resolve().parents[2]
LANES = ROOT / "reference/agentmem_ref/evaluation/lanes"
DECLARATION = ROOT / "reports/runtime/baseline-v7-declaration.json"
SCORED_DECLARATION_BLOB = "981108866e45a46b9e96ab283517324d6349e586"
PAIRS = {
    "amb-precisionmembench-retrieval-v7-scope-distinct-v2":
        ROOT / "reports/validation/v7-integration/amb-scope-distinct-successor/"
               "amb-precisionmembench-retrieval-v7-scope-distinct-v1.json",
    "longmemeval-s-retrieval-parity-v7-successor-v1": LANES / "longmemeval-s-retrieval-parity-v7.json",
}
CHANGED = {"lane_id", "frozen_on", "description", "freeze_rationale"}


def _importer(name: str):
    spec = importlib.util.spec_from_file_location(name, ROOT / "scripts" / f"{name}.py")
    module = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(module)
    return module


def _blob(path: Path) -> str:
    return subprocess.run(["git", "hash-object", "--no-filters", str(path)], cwd=ROOT,
                          capture_output=True, text=True, check=True).stdout.strip()


def _replace_blob(node, old: str, new: str):
    if isinstance(node, dict):
        return {k: (new if k == "declaration_blob" and v == old else _replace_blob(v, old, new)) for k, v in node.items()}
    if isinstance(node, list):
        return [_replace_blob(v, old, new) for v in node]
    return node


class V7SuccessorLanes(unittest.TestCase):
    def setUp(self):
        self.live_blob = _blob(DECLARATION)
        self.lanes = {lane_id: json.loads((LANES / f"{lane_id}.json").read_text(encoding="utf-8")) for lane_id in PAIRS}
        self.predecessors = {lane_id: json.loads(path.read_text(encoding="utf-8")) for lane_id, path in PAIRS.items()}

    def test_the_declaration_names_exactly_the_successors(self):
        declaration = json.loads(DECLARATION.read_text(encoding="utf-8"))
        lanes = {e["ref"] for e in declaration["acceptance_evidence_required"] if e["kind"] == "lane"}
        self.assertEqual(lanes, set(PAIRS))
        self.assertNotEqual(self.live_blob, SCORED_DECLARATION_BLOB)

    def test_successors_are_frozen_unscored_and_valid(self):
        for lane_id, lane in self.lanes.items():
            with self.subTest(lane=lane_id):
                validate_lane(lane)
                self.assertEqual(lane["lane_id"], lane_id)
                self.assertEqual(lane["status"], "frozen")
                self.assertTrue(lane["frozen_before_any_score"])
                self.assertEqual(lane["frozen_on"], "2026-12-23")
                self.assertFalse(any(row["status"] == "accepted" for row in lane["systems"]))

    def test_only_identity_and_declaration_pins_differ_from_the_predecessor(self):
        for lane_id, lane in self.lanes.items():
            old = self.predecessors[lane_id]
            with self.subTest(lane=lane_id):
                for key in set(old) | set(lane):
                    if key not in CHANGED:
                        self.assertEqual(lane.get(key), _replace_blob(old.get(key), SCORED_DECLARATION_BLOB, self.live_blob), key)
                self.assertTrue(lane["description"].endswith(old["description"]))
                self.assertEqual(lane["freeze_rationale"][1:], old["freeze_rationale"])
                self.assertIn(old["lane_id"], lane["freeze_rationale"][0])

    def test_successors_pin_the_live_declaration_and_predecessors_keep_theirs(self):
        def blobs(node):
            if isinstance(node, dict):
                return [v for k, v in node.items() if k == "declaration_blob"] + [b for v in node.values() for b in blobs(v)]
            if isinstance(node, list):
                return [b for v in node for b in blobs(v)]
            return []
        for lane_id in PAIRS:
            with self.subTest(lane=lane_id):
                self.assertEqual(set(blobs(self.lanes[lane_id])), {self.live_blob})
                self.assertEqual(set(blobs(self.predecessors[lane_id])), {SCORED_DECLARATION_BLOB})

    def test_importers_admit_only_the_live_posture_for_successors(self):
        identity = {"runtime_baseline_state": "TRANSITION", "runtime_baseline_line": "Runtime Baseline equivalence: TRANSITION"}
        for importer_name, lane_id in (("import_amb_lane_evidence", "amb-precisionmembench-retrieval-v7-scope-distinct-v2"),
                                       ("import_longmemeval_lane_evidence", "longmemeval-s-retrieval-parity-v7-successor-v1")):
            importer = _importer(importer_name)
            lane = validate_lane(self.lanes[lane_id])
            with self.subTest(lane=lane_id, case="live declaration admitted"):
                bound = importer.runtime_baseline_binding({**identity, "declaration_blob": self.live_blob}, lane)
                self.assertEqual(bound["declared_successor"], "agent-memory-runtime-baseline-v7")
            with self.subTest(lane=lane_id, case="scored declaration refused"), self.assertRaises(importer.ImportError_):
                importer.runtime_baseline_binding({**identity, "declaration_blob": SCORED_DECLARATION_BLOB}, lane)


    def test_importers_read_a_successor_as_its_predecessors_generation(self):
        # the LongMemEval importer requires the agent_memory row's cross_fact records from
        # generation 5 on; a successor id must not read as generation 1 and drop that rule
        for importer_name, lane_id, generation in (
                ("import_amb_lane_evidence", "amb-precisionmembench-retrieval-v7-scope-distinct-v2", 7),
                ("import_longmemeval_lane_evidence", "longmemeval-s-retrieval-parity-v7-successor-v1", 7),
                ("import_longmemeval_lane_evidence", "longmemeval-s-retrieval-parity-v7", 7),
                ("import_longmemeval_lane_evidence", "longmemeval-s-retrieval-parity-v6", 6),
                ("import_longmemeval_lane_evidence", "longmemeval-s-retrieval-parity", 1)):
            with self.subTest(lane=lane_id):
                self.assertEqual(_importer(importer_name).lane_generation({"lane_id": lane_id}), generation)

if __name__ == "__main__":
    unittest.main()

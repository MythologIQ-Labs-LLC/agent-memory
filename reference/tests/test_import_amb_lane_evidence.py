"""Raw AMB lane artifacts become bound evidence records only through verified import (#640)."""

from __future__ import annotations

import hashlib
import importlib.util
import json
import tempfile
import unittest
from unittest import mock
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[2]
SCRIPT = REPO_ROOT / "scripts" / "import_amb_lane_evidence.py"
LANE_FILE = "reference/agentmem_ref/evaluation/lanes/amb-precisionmembench-retrieval-v1.json"


def _load_script():
    spec = importlib.util.spec_from_file_location("import_amb_lane_evidence", SCRIPT)
    module = importlib.util.module_from_spec(spec)
    assert spec.loader is not None
    spec.loader.exec_module(module)
    return module


def _sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


V2_LANE_FILE = "reference/agentmem_ref/evaluation/lanes/amb-precisionmembench-retrieval-v2.json"


def _lane(lane_file: str = LANE_FILE) -> dict:
    return json.loads((REPO_ROOT / lane_file).read_text(encoding="utf-8"))


def _write_artifact(root: Path, run_id: str, memory: str, revision: str, *, results: list[dict], identity_overrides: dict | None = None, lane_file: str = LANE_FILE) -> Path:
    lane = _lane(lane_file)
    artifact = root / run_id / f"amb-precisionmembench-single-turn-{memory}-{revision}"
    (artifact / "precisionmembench" / f"{memory}-{revision[:12]}" / "retrieval").mkdir(parents=True)
    summary = {
        "dataset": "precisionmembench",
        "split": "single-turn",
        "category": None,
        "memory_provider": memory,
        "run_name": f"{memory}-{revision[:12]}",
        "mode": "retrieval",
        "oracle": False,
        "total_queries": len(results),
        "correct": sum(1 for r in results if r["correct"]),
        "accuracy": sum(1 for r in results if r["correct"]) / len(results),
        "ingestion_time_ms": 12.5,
        "ingested_docs": 35,
        "answer_llm": None,
        "judge_llm": None,
        "results": results,
    }
    identity = {
        "agent_memory_revision": revision,
        "amb_pmb_return_cap": None,
        "amb_revision": lane["harness"]["revision"],
        "answer_model": None,
        "judge_model": None,
        "authority_effect": "none",
        "dataset": "precisionmembench",
        "split": "single-turn",
        "mode": "retrieval",
        "memory": memory,
        "query_limit": "0",
        "full_selection": True,
        "lane_id": lane["lane_id"],
        "lane_file": lane_file,
        "harness_constraints": {"uv_lock_git_blob": lane["execution"]["environment"]["harness_lock"]["git_blob"]},
        "resolved_packages": {"mem0ai": "2.2.1"},
        "mem0_optional_components": {"fastembed_installed": False, "spacy_installed": False},
        "workflow_run_id": run_id,
    }
    identity.update(identity_overrides or {})
    files = {
        "execution-identity.json": json.dumps(identity, indent=2, sort_keys=True).encode(),
        "amb-constraints.txt": b"torch==2.10.0\n",
        "amb-constraints-provenance.json": b"{}\n",
        "precisionmembench-selfcheck.txt": b"43/43 77/77\n",
        f"precisionmembench/{memory}-{revision[:12]}/retrieval/single-turn.json": json.dumps(summary, indent=2).encode(),
    }
    for name, payload in files.items():
        (artifact / name).write_bytes(payload)
    listing = "\n".join(f"./{name}" for name in sorted(files)) + "\n./files.txt\n"
    (artifact / "files.txt").write_text(listing, encoding="utf-8")
    inventory = "".join(f"{_sha(payload)}  ./{name}\n" for name, payload in files.items())
    inventory += f"{_sha(listing.encode())}  ./files.txt\n"
    (artifact / "sha256.txt").write_text(inventory, encoding="utf-8")
    return artifact


def _results(n_active_pass: int) -> list[dict]:
    lane = _lane()
    total = lane["dataset"]["query_count"]
    results = []
    for index in range(total):
        pass_type = "active" if index < 43 else ("structural" if index < 68 else "trivially-empty")
        correct = pass_type == "active" and index < n_active_pass
        results.append(
            {
                "query_id": f"case-{index}",
                "correct": correct,
                "retrieve_time_ms": 10.0,
                "meta": {
                    "pass_type": pass_type,
                    "active_pass": correct and pass_type == "active",
                    "retrieval_precision": 0.5 if pass_type == "active" else None,
                    "retrieval_recall": 1.0 if pass_type == "active" else None,
                    "resolution": {"source_id": 3},
                },
            }
        )
    return results


class ImportAmbLaneEvidenceTests(unittest.TestCase):
    def setUp(self):
        self.module = _load_script()

    def test_import_copies_verified_files_and_binds_the_row(self):
        with tempfile.TemporaryDirectory() as temporary:
            runs = Path(temporary) / "runs"
            out = Path(temporary) / "out"
            _write_artifact(runs, "123", "mem0-explicit", "b" * 40, results=_results(4))
            self.module.main(["--runs-dir", str(runs), "--output-root", str(out), "--no-fetch", "--lane-at-head"])
            destination = out / "amb-precisionmembench-retrieval-v1" / f"mem0-explicit-{'b' * 12}"
            record = json.loads((destination / "evidence.json").read_text(encoding="utf-8"))
            lane = _lane()
            self.assertEqual(record["input"]["sha256"], lane["dataset"]["input_sha256"])
            self.assertEqual(record["input"]["corpus_class"], "external_frozen")
            self.assertEqual(record["system"]["id"], "mem0-oss")
            self.assertEqual(record["system"]["revision"], "94c3fe9f238f3dbf29c9ce98643bd71eb13077cd")
            self.assertEqual(record["row"]["role"], "comparator")
            self.assertEqual(record["native_summary"]["active_passes"], 4)
            self.assertEqual(record["native_summary"]["active_total"], 43)
            self.assertEqual(record["native_summary"]["total_passes"], 4)
            self.assertEqual(record["native_summary"]["mean_precision"], 0.5)
            self.assertEqual(record["native_summary"]["id_resolution"], {"source_id": 231})
            self.assertEqual(record["authority_effect"], "none")
            for name in ("single-turn.json", "execution-identity.json", "sha256.txt", "files.txt"):
                self.assertTrue((destination / name).is_file(), name)
            self.assertEqual(record["files"]["single-turn.json"], _sha((destination / "single-turn.json").read_bytes()))

    def test_second_import_at_same_commit_refuses_and_preserves_all_evidence_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            runs = Path(temporary) / "runs"
            out = Path(temporary) / "out"
            _write_artifact(runs, "201", "bm25", "a" * 40, results=_results(4))
            args = ["--runs-dir", str(runs), "--output-root", str(out), "--no-fetch", "--lane-at-head"]
            self.module.main(args)
            dest = out / "amb-precisionmembench-retrieval-v1" / f"bm25-{'a' * 12}"
            original = {p.name: p.read_bytes() for p in dest.iterdir() if p.is_file()}
            with self.assertRaisesRegex(self.module.ImportError_, "already exists"):
                self.module.main(args)
            self.assertEqual({p.name: p.read_bytes() for p in dest.iterdir() if p.is_file()}, original)
            self.assertEqual([p.name for p in dest.parent.iterdir()], [dest.name])

    def test_preexisting_empty_destination_is_never_replaced(self):
        with tempfile.TemporaryDirectory() as temporary:
            runs = Path(temporary) / "runs"
            out = Path(temporary) / "out"
            _write_artifact(runs, "202", "bm25", "a" * 40, results=_results(4))
            dest = out / "amb-precisionmembench-retrieval-v1" / f"bm25-{'a' * 12}"
            dest.mkdir(parents=True)
            with self.assertRaisesRegex(self.module.ImportError_, "already exists"):
                self.module.main(["--runs-dir", str(runs), "--output-root", str(out), "--no-fetch", "--lane-at-head"])
            self.assertTrue(dest.is_dir())
            self.assertEqual(list(dest.iterdir()), [])
            self.assertEqual([p.name for p in dest.parent.iterdir()], [dest.name])

    def test_atomic_publisher_refuses_raced_empty_destination(self):
        # Linux Path.rename replaces an empty directory. The no-replace
        # primitive must refuse even after a successful preflight check.
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage, target = root / "stage", root / "imported"
            stage.mkdir()
            (stage / "evidence.json").write_text("verified", encoding="utf-8")
            self.assertFalse(target.exists())
            target.mkdir()  # Uncooperative writer wins the final-check race.
            with self.assertRaisesRegex(self.module.ImportError_, "already exists"):
                self.module.publish_directory_no_replace(stage, target)
            self.assertEqual(list(target.iterdir()), [], "racer-owned directory replaced")
            self.assertEqual((stage / "evidence.json").read_text(encoding="utf-8"), "verified")

    def test_atomic_publisher_succeeds_on_absent_destination(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage, target = root / "stage", root / "imported"
            stage.mkdir()
            (stage / "evidence.json").write_text("verified", encoding="utf-8")
            self.module.publish_directory_no_replace(stage, target)
            self.assertFalse(stage.exists())
            self.assertEqual((target / "evidence.json").read_text(encoding="utf-8"), "verified")

    def test_atomic_publisher_refuses_raced_symlink_target(self):
        with tempfile.TemporaryDirectory() as temporary:
            root = Path(temporary)
            stage, target, victim = root / "stage", root / "imported", root / "victim"
            stage.mkdir()
            victim.mkdir()
            (victim / "sentinel").write_text("do not touch", encoding="utf-8")
            (stage / "evidence.json").write_text("verified", encoding="utf-8")
            target.symlink_to(victim, target_is_directory=True)
            with self.assertRaisesRegex(self.module.ImportError_, "already exists"):
                self.module.publish_directory_no_replace(stage, target)
            self.assertEqual((victim / "sentinel").read_text(encoding="utf-8"), "do not touch")
            self.assertTrue(stage.exists())

    def test_unresolved_claim_refuses_instead_of_racing_or_replacing_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            runs = Path(temporary) / "runs"
            out = Path(temporary) / "out"
            _write_artifact(runs, "204", "bm25", "a" * 40, results=_results(4))
            dest = out / "amb-precisionmembench-retrieval-v1" / f"bm25-{'a' * 12}"
            dest.parent.mkdir(parents=True)
            claim = dest.parent / f".{dest.name}.import-claim"
            claim.mkdir()
            with self.assertRaisesRegex(self.module.ImportError_, "already claimed"):
                self.module.main(["--runs-dir", str(runs), "--output-root", str(out), "--no-fetch", "--lane-at-head"])
            self.assertFalse(dest.exists())
            self.assertTrue(claim.is_dir(), "a foreign claim must not be deleted by a refused importer")
            self.assertEqual([p.name for p in dest.parent.iterdir()], [claim.name])

    def test_late_inventory_failure_cleans_stage_without_publishing_partial_evidence(self):
        with tempfile.TemporaryDirectory() as temporary:
            runs = Path(temporary) / "runs"
            out = Path(temporary) / "out"
            artifact = _write_artifact(runs, "203", "bm25", "a" * 40, results=_results(4))
            summary = next(artifact.glob("precisionmembench/*/retrieval/single-turn.json"))
            summary.write_bytes(summary.read_bytes() + b" ")
            dest = out / "amb-precisionmembench-retrieval-v1" / f"bm25-{'a' * 12}"
            with self.assertRaisesRegex(self.module.ImportError_, "copied digest"):
                self.module.main(["--runs-dir", str(runs), "--output-root", str(out), "--no-fetch", "--lane-at-head"])
            self.assertFalse(dest.exists())
            self.assertEqual(list(dest.parent.iterdir()), [])

    def test_identity_changed_after_validation_refuses_even_if_inventory_matches_new_bytes(self):
        with tempfile.TemporaryDirectory() as temporary:
            runs = Path(temporary) / "runs"
            out = Path(temporary) / "out"
            artifact = _write_artifact(runs, "205", "bm25", "a" * 40, results=_results(4))
            identity_path = artifact / "execution-identity.json"
            inventory_path = artifact / "sha256.txt"
            original = self.module.lane_at_revision

            def change_identity(*args, **kwargs):
                lane = original(*args, **kwargs)
                prior = identity_path.read_bytes()
                identity = json.loads(prior)
                identity["workflow_run_id"] = "999"
                changed = json.dumps(identity, sort_keys=True).encode()
                identity_path.write_bytes(changed)
                inventory_path.write_text(inventory_path.read_text().replace(_sha(prior), _sha(changed)))
                return lane

            with mock.patch.object(self.module, "lane_at_revision", side_effect=change_identity):
                with self.assertRaisesRegex(self.module.ImportError_, "execution identity changed"):
                    self.module.main(["--runs-dir", str(runs), "--output-root", str(out), "--no-fetch", "--lane-at-head"])
            self.assertFalse(list(out.rglob("evidence.json")))
            self.assertFalse(list(out.rglob("*.import-claim")))
            self.assertFalse(list(out.rglob("*.stage-*")))

    def test_inventory_changed_after_validation_refuses_even_when_staged_payload_matches_original(self):
        with tempfile.TemporaryDirectory() as temporary:
            runs = Path(temporary) / "runs"
            out = Path(temporary) / "out"
            artifact = _write_artifact(runs, "206", "bm25", "a" * 40, results=_results(4))
            inventory_path = artifact / "sha256.txt"
            identity_path = artifact / "execution-identity.json"
            original = self.module.shutil.copyfile

            def change_inventory(source, destination, *args, **kwargs):
                if Path(source) == inventory_path:
                    digest = _sha(identity_path.read_bytes())
                    inventory_path.write_text(inventory_path.read_text().replace(digest, "0" * 64))
                return original(source, destination, *args, **kwargs)

            with mock.patch.object(self.module.shutil, "copyfile", side_effect=change_inventory):
                with self.assertRaisesRegex(self.module.ImportError_, "inventory changed"):
                    self.module.main(["--runs-dir", str(runs), "--output-root", str(out), "--no-fetch", "--lane-at-head"])
            self.assertFalse(list(out.rglob("evidence.json")))
            self.assertFalse(list(out.rglob("*.import-claim")))
            self.assertFalse(list(out.rglob("*.stage-*")))

    def test_agent_memory_row_binds_the_executing_repository_revision(self):
        with tempfile.TemporaryDirectory() as temporary:
            runs = Path(temporary) / "runs"
            out = Path(temporary) / "out"
            _write_artifact(runs, "124", "agent-memory", "c" * 40, results=_results(2))
            self.module.main(["--runs-dir", str(runs), "--output-root", str(out), "--no-fetch", "--lane-at-head"])
            record = json.loads((out / "amb-precisionmembench-retrieval-v1" / f"agent-memory-{'c' * 12}" / "evidence.json").read_text())
            self.assertEqual(record["system"]["id"], "agent-memory")
            self.assertEqual(record["system"]["revision"], "c" * 40)
            self.assertEqual(record["row"]["role"], "control")

    def test_v2_lane_binds_bridge_blobs_lane_digest_and_the_baseline_posture(self):
        lane = _lane(V2_LANE_FILE)
        control = next(row for row in lane["systems"] if row["role"] == "control")
        posture = control["configuration"]["runtime_baseline_posture"]
        pinned = {path: blob for path, blob in lane["harness"]["source_blobs"].items() if path.startswith("reference/")}
        self.assertEqual(set(pinned), {"reference/amb_agent_memory_bridge.py", "reference/amb_mem0_explicit_bridge.py"})
        digest = self.module.lane_digest(self.module.validate_lane(lane))
        bound = {
            "bridge_blobs": pinned,
            "lane_digest_sha256": digest,
            "runtime_baseline_state": "TRANSITION",
            "runtime_baseline_line": "Runtime Baseline equivalence: TRANSITION; ...",
            "declaration_blob": posture["declaration_blob"],
        }
        with tempfile.TemporaryDirectory() as temporary:
            runs = Path(temporary) / "runs"
            out = Path(temporary) / "out"
            _write_artifact(runs, "301", "agent-memory", "e" * 40, results=_results(3), identity_overrides=bound, lane_file=V2_LANE_FILE)
            self.module.main(["--runs-dir", str(runs), "--output-root", str(out), "--no-fetch", "--lane-at-head"])
            record = json.loads((out / "amb-precisionmembench-retrieval-v2" / f"agent-memory-{'e' * 12}" / "evidence.json").read_text())
            self.assertEqual(record["system"]["runtime_baseline"]["state"], "TRANSITION")
            self.assertEqual(record["system"]["runtime_baseline"]["declaration_blob"], posture["declaration_blob"])
            self.assertEqual(record["lane_digest_at_execution"], digest)
        cases = [
            ({**bound, "bridge_blobs": {**pinned, "reference/amb_agent_memory_bridge.py": "0" * 40}}, "pinned blobs"),
            ({**bound, "lane_digest_sha256": None}, "lane digest"),
            ({**bound, "runtime_baseline_state": "FAIL"}, "not admitted by the lane's posture"),
            ({**bound, "declaration_blob": "1" * 40}, "declaration blob"),
            ({key: value for key, value in bound.items() if key != "runtime_baseline_state"}, "not admitted by the lane's posture"),
        ]
        for overrides, message in cases:
            with self.subTest(message=message), tempfile.TemporaryDirectory() as temporary:
                runs = Path(temporary) / "runs"
                _write_artifact(runs, "302", "agent-memory", "e" * 40, results=_results(3), identity_overrides=overrides, lane_file=V2_LANE_FILE)
                with self.assertRaisesRegex(self.module.ImportError_, message):
                    self.module.main(["--runs-dir", str(runs), "--output-root", str(Path(temporary) / "out"), "--no-fetch", "--lane-at-head"])

    def test_import_refuses_tampered_or_off_lane_artifacts(self):
        cases = [
            ({"full_selection": False}, "full-selection"),
            ({"amb_pmb_return_cap": "5"}, "full-selection"),
            ({"lane_id": None}, "did not execute a lane"),
            ({"amb_revision": "0" * 40}, "harness revision"),
            ({"memory": "cognee"}, "no row for provider"),
            ({"harness_constraints": {"uv_lock_git_blob": "1" * 40}}, "lock blob"),
            ({"workflow_run_id": "999"}, "workflow_run_id"),
        ]
        for overrides, message in cases:
            with self.subTest(overrides=overrides), tempfile.TemporaryDirectory() as temporary:
                runs = Path(temporary) / "runs"
                memory = overrides.get("memory", "bm25")
                _write_artifact(runs, "125", memory, "d" * 40, results=_results(0), identity_overrides=overrides)
                with self.assertRaisesRegex(self.module.ImportError_, message):
                    self.module.main(["--runs-dir", str(runs), "--output-root", str(Path(temporary) / "out"), "--no-fetch", "--lane-at-head"])
        with tempfile.TemporaryDirectory() as temporary:
            runs = Path(temporary) / "runs"
            artifact = _write_artifact(runs, "126", "bm25", "e" * 40, results=_results(0))
            summary_path = next(artifact.glob("precisionmembench/*/retrieval/single-turn.json"))
            summary_path.write_text(summary_path.read_text() + "\n", encoding="utf-8")
            with self.assertRaisesRegex(self.module.ImportError_, "inventory"):
                self.module.main(["--runs-dir", str(runs), "--output-root", str(Path(temporary) / "out"), "--no-fetch", "--lane-at-head"])


if __name__ == "__main__":
    unittest.main()


M = _load_script()


class RecallControlSidecarJoinTests(unittest.TestCase):
    """plan-644-lanes-v4 L9: the AMB shadow sidecar joins over non-blank-query cases only."""

    V3_CONTROL = REPO_ROOT / "reports/benchmarks/amb/amb-precisionmembench-retrieval-v3/agent-memory-04bb286f90f1/single-turn.json"

    def _results(self) -> list[dict]:
        return json.loads(self.V3_CONTROL.read_text(encoding="utf-8"))["results"]

    @staticmethod
    def _lines(results: list[dict]) -> list[str]:
        asked = [case for case in results if (case.get("query") or "").strip()]
        block = {"response": {"decision_status": "complete"}, "usage": {"controller_decisions_used": 1, "fallback_events": []},
                 "actual_stop": {"actual_stop_reason": "frontier_exhausted", "stop_class": "search_space"},
                 "shadow_delta": {"lexical": {"proposed_limit": 8, "actual_count": 12, "would_truncate": True}},
                 "authority_effect": "none"}
        return [json.dumps({"call_index": index, "scope": f"scope:{case['query_id']}",
                            "query_sha256": hashlib.sha256(case["query"].encode("utf-8")).hexdigest(),
                            "budget": 20, "recall_control": block}) for index, case in enumerate(asked)]

    def test_retained_v3_cases_join_with_four_blank_queries_reported_as_no_recall(self):
        results = self._results()
        joined = M.join_recall_control_sidecar(self._lines(results), results)
        self.assertEqual((joined["records"], joined["no_recall_executed_cases"]), (73, 4))
        self.assertEqual(joined["actual_stop_reason_counts"], {"frontier_exhausted": 73})
        self.assertEqual(joined["decision_status_counts"], {"complete": 73})
        self.assertEqual(joined["would_truncate_case_counts"], {"lexical": 73})
        self.assertEqual(joined["authority_effect"], "none")
        self.assertEqual(M.row_recall_control({"configuration": {}}), "off")

    def test_any_mismatch_refuses_rather_than_counting_zero(self):
        results = self._results()
        lines = self._lines(results)
        cases = [
            (lines[:-1], "72 records for 73"),
            (lines + [json.dumps({**json.loads(lines[-1]), "call_index": 73})], "adjacent duplicate"),
            ([lines[1], lines[0], *lines[2:]], "not contiguous"),
            ([*lines[:5], lines[6], lines[5], *lines[7:]], "not contiguous"),
        ]
        swapped = [json.loads(line) for line in lines]
        swapped[5]["query_sha256"], swapped[6]["query_sha256"] = swapped[6]["query_sha256"], swapped[5]["query_sha256"]
        cases.append(([json.dumps(item) for item in swapped], "does not match case"))
        timed = [json.loads(line) for line in lines]
        timed[0]["recall_control"]["usage"]["elapsed_ms"] = 1.5
        cases.append(([json.dumps(item) for item in timed], "authority-free deterministic"))
        for bad, message in cases:
            with self.assertRaisesRegex(M.ImportError_, message):
                M.join_recall_control_sidecar(bad, results)
        retrieved_blank = json.loads(json.dumps(results))
        blank = next(case for case in retrieved_blank if not case["query"].strip())
        blank["retrieve_time_ms"] = 3.0
        with self.assertRaisesRegex(M.ImportError_, "shows a retrieval"):
            M.join_recall_control_sidecar(lines, retrieved_blank)

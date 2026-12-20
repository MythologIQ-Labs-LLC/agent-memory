"""Compare a downloaded frozen hosted v7 control with accepted v6 and local diagnostic.

This is an evidence-only verifier. It never grants acceptance or changes a lane.
"""
from __future__ import annotations
import argparse
import gzip
import hashlib
import json
from pathlib import Path
from zipfile import ZipFile

CANDIDATE = "a3906c270e517fb2e777efc04163c0821d323d6a"
RUNTIME_TREE = "975b09412b096a9eac4a92478e7d3a39700ba5d9"
DECLARATION = "981108866e45a46b9e96ab283517324d6349e586"
DATASET = "d6f21ea9d60a0d56f34a05b609c79c88a451d2ae03597821ea3d5a9678c3a442"
LANE = "longmemeval-s-retrieval-parity-v7"
DROP = {"ingest_seconds", "recall_seconds"}


def sha(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def strict(value):
    return json.dumps(value, sort_keys=True, separators=(",", ":"), ensure_ascii=True, allow_nan=False)


def row_content(row):
    return {key: value for key, value in row.items() if key not in DROP}


def backend(report, plane):
    return report["planes"][plane]["backends"]["agent_memory"]


def compare(new, older, old_rows, plane):
    n = backend(new, plane)
    o = backend(older, plane)
    new_rows = n["rows"]
    ids = [r["question_id"] for r in new_rows]
    old_ids = [r["question_id"] for r in old_rows]
    assert len(ids) == len(old_ids) == len(set(ids)) == 500 and ids == old_ids
    assert strict(new["input"]) == strict(older["input"])
    assert strict(new["execution"]["agent_memory_configuration"]) == strict(older["execution"]["agent_memory_configuration"])
    fields = sorted(set(n) | set(o))
    summary = {k: k in n and k in o and strict(n[k]) == strict(o[k]) for k in fields if k not in {"rows", "timing"}}
    diffs = [r["question_id"] for r, s in zip(new_rows, old_rows) if strict(row_content(r)) != strict(row_content(s))]
    return {"ordered_unique_question_ids": True, "row_count": len(ids), "non_timing_equal_rows": len(ids) - len(diffs), "different_question_ids": diffs, "same_input": True, "same_configuration": True, "backend_summary_field_equality": summary, "strict_non_timing_parity": "EQUAL" if not diffs and all(summary.values()) else "DIFFERENT"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--repo", type=Path, required=True)
    parser.add_argument("--archive", type=Path, required=True)
    parser.add_argument("--archive-sha256", required=True)
    parser.add_argument("--run-id", required=True)
    parser.add_argument("--artifact-id", required=True)
    parser.add_argument("--plane", choices=("session", "turn"), required=True)
    parser.add_argument("--imported-record", type=Path, required=True)
    args = parser.parse_args()
    plane = args.plane
    archive = args.archive.read_bytes()
    assert sha(archive) == args.archive_sha256
    raw_name = f"{plane}-agent_memory.json"
    with ZipFile(args.archive) as z:
        names = z.namelist()
        assert len(names) == len(set(names)) == 5
        assert set(names) == {"execution-identity.json", "files.txt", "lane-validation.json", raw_name, "sha256.txt"}
        hashes = {line.split("  ", 1)[1].removeprefix("./"): line.split("  ", 1)[0] for line in z.read("sha256.txt").decode().splitlines()}
        assert set(hashes) == set(names) - {"sha256.txt"}
        assert all(sha(z.read(name)) == digest for name, digest in hashes.items())
        listed = {x.strip().removeprefix("./") for x in z.read("files.txt").decode().splitlines() if x.strip()}
        assert listed == set(names) - {"sha256.txt"}
        ident = json.loads(z.read("execution-identity.json"))
        new = json.loads(z.read(raw_name))
    assert ident["agent_memory_revision"] == CANDIDATE and str(ident["workflow_run_id"]) == args.run_id
    assert ident["declaration_blob"] == DECLARATION and ident["lane_id"] == LANE
    assert ident["granularity"] == plane and ident["backend"] == "agent_memory" and ident["full_selection"] is True and ident["subset_size"] == "0"
    assert ident["input_sha256"] == DATASET and ident["authority_effect"] == "none" and ident["runtime_baseline_state"] == "TRANSITION"
    assert new["execution"]["agent_memory_revision"] == CANDIDATE and new["execution"]["agent_memory_worktree_dirty"] is False
    assert new["execution"]["agent_memory_package_version"] == ident["resolved_packages"]["agent-memory-reference"] == "0.2.0"
    passes = new["execution"]["input_loading"]["passes"]
    assert len(passes) == 2 and all(x["sha256"] == DATASET for x in passes)
    old_dir = next((args.repo / "reports/benchmarks/longmemeval/longmemeval-s-retrieval-parity-v6").glob(f"agent_memory-{plane}-*"))
    base_path, rows_path = old_dir / "report.json", old_dir / "report.rows.json.gz"
    v6, rows = json.loads(base_path.read_bytes()), json.loads(gzip.decompress(rows_path.read_bytes()))[plane]["agent_memory"]
    base_evidence = json.loads((old_dir / "evidence.json").read_bytes())
    for p in (base_path, rows_path): assert sha(p.read_bytes()) == base_evidence["files"][p.name]
    local_path = args.repo / f"reports/validation/770-longmemeval-local-20261219/{raw_name}.gz"
    local_raw = gzip.decompress(local_path.read_bytes()); local = json.loads(local_raw)
    local_receipt = json.loads((local_path.parent / f"{plane}-parity.json").read_bytes())
    assert sha(local_raw) == local_receipt["report_sha256"]
    v6_comparison = compare(new, v6, rows, plane)
    local_comparison = compare(new, local, backend(local, plane)["rows"], plane)
    imported = json.loads(args.imported_record.read_bytes())
    assert imported["workflow_run"]["id"] == args.run_id and imported["raw_report"]["sha256"] == hashes[raw_name]
    assert imported["input"]["sha256"] == DATASET and imported["input"]["verified_by"] == "re-hashed from the pinned hub URL at import"
    assert all(sha((args.imported_record.parent / k).read_bytes()) == v for k, v in imported["files"].items())
    out = {"evidence_class": "hosted_artifact_independent_local_verification", "acceptance": "not_granted", "workflow_run_id": args.run_id, "artifact_id": args.artifact_id, "archive_sha256": args.archive_sha256, "manifest_verified_payloads": hashes, "workflow_identity": ident, "candidate_runtime_tree": RUNTIME_TREE, "fixture_hashes_verified_in_hosted_report": passes, "baseline_report_sha256": sha(base_path.read_bytes()), "baseline_rows_sha256": sha(rows_path.read_bytes()), "local_raw_report_sha256": sha(local_raw), "accepted_v6_comparison": v6_comparison, "previous_local_comparison": local_comparison, "headline": backend(new, plane)["aggregate"]["headline"], "failures": backend(new, plane)["failures"], "evaluated_question_count": backend(new, plane)["aggregate"]["evaluated_question_count"], "local_import": {"record_sha256": sha(args.imported_record.read_bytes()), "input": imported["input"], "authority_effect": imported["authority_effect"]}, "official_hosted_import": "not yet executed; unchanged importer executed locally with full pinned fixture rehash"}
    print(json.dumps(out, indent=2, sort_keys=True))
    assert v6_comparison["strict_non_timing_parity"] == local_comparison["strict_non_timing_parity"] == "EQUAL"


if __name__ == "__main__":
    main()

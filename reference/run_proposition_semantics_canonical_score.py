#!/usr/bin/env python3
"""Run frozen #597 representation/boundary diagnostics over existing predictions."""
from __future__ import annotations

import argparse
import hashlib
import json
import re
from pathlib import Path
from typing import Any, Mapping

import proposition_semantics_canonical_evaluator as canonical
import proposition_semantics_evaluator as legacy

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "reference/fixtures/benchmarks/proposition-semantics"
RUBRIC = FIXTURES / "canonical-conformance-rubric-597-v1.md"


def digest(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def partition(items: list[dict[str, Any]], sample: list[dict[str, Any]],
              predictions: Mapping[str, Mapping[str, Any]]) -> dict[str, Any]:
    meta = {item["item_id"]: item for item in sample}
    ids = {item["item_id"] for item in items}
    if (len(meta) != len(sample) or len(ids) != len(items) or ids != set(meta)
            or set(predictions) - ids):
        raise ValueError("sample/gold/prediction identity mismatch")
    if any(row["part"] not in {"R", "S"} for row in sample):
        raise ValueError("invalid sample partition")
    random = [item for item in items if meta[item["item_id"]]["part"] == "R"]
    stratified = [item for item in items if meta[item["item_id"]]["part"] == "S"]
    strata = sorted({meta[item["item_id"]]["stratum"] for item in stratified})
    return {
        "random_part_R": canonical.evaluate(random, predictions),
        "stratified_part_S": {
            stratum: canonical.evaluate(
                [item for item in stratified if meta[item["item_id"]]["stratum"] == stratum],
                predictions,
            ) for stratum in strata
        },
        "all_items_diagnostic_not_population_estimate": canonical.evaluate(items, predictions),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--predictions", required=True, type=Path)
    parser.add_argument("--prediction-source-revision", required=True,
                        help="declared Git revision used for the prior runtime prediction artifact")
    parser.add_argument("--output", required=True, type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"[0-9a-f]{40}", args.prediction_source_revision):
        parser.error("prediction-source-revision must be a complete lowercase Git SHA")
    out, infile = args.output.resolve(), args.predictions.resolve()
    if out == infile or out.is_relative_to(FIXTURES.resolve()):
        parser.error("output must not overwrite prediction input or fixtures")
    gold = legacy.load_gold(FIXTURES / "gold-v1.json")
    manifest = json.loads((FIXTURES / "sample-v1.manifest.json").read_bytes())
    sample_path = FIXTURES / "sample-v1.json"
    if manifest["sample"]["sample_file_sha256"] != digest(sample_path):
        raise ValueError("sample digest mismatch")
    sample = json.loads(sample_path.read_bytes())["items"]
    if len(sample) != manifest["sample"]["size"]:
        raise ValueError("sample size mismatch")
    prediction_bytes = infile.read_bytes()
    predictions = json.loads(prediction_bytes)
    report = {
        "schema_version": 1,
        "issue": 597,
        "evidence_class": "representation conformance diagnostic, not semantic acceptance",
        "rubric_version": canonical.RUBRIC_VERSION,
        "rubric_sha256": digest(RUBRIC),
        "evaluator_sha256": digest(Path(canonical.__file__)),
        "prediction_artifact": {
            "sha256": hashlib.sha256(prediction_bytes).hexdigest(),
            "declared_source_revision": args.prediction_source_revision,
        },
        "gold": {
            "manifest_sha256": digest(FIXTURES / "gold-v1.json"),
            "accepted_source": gold["accepted_source"],
            "sample_sha256": digest(sample_path),
            "item_count": len(gold["items"]),
        },
        **partition(gold["items"], sample, predictions),
    }
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(json.dumps(report, indent=2, sort_keys=True) + "\n", encoding="utf-8")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

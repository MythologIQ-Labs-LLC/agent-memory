#!/usr/bin/env python3
"""Import raw AMB same-harness lane artifacts into committed evidence records (#640).

A lane row becomes acceptable evidence only when its raw harness artifact and execution
identity are committed next to a record that binds them to the frozen lane. This script
takes the artifacts the ``Independent AMB Competitive Run`` workflow uploaded (as laid out
by ``gh run download``: ``<runs-dir>/<run_id>/<artifact-name>/...``) and writes, per row,
``reports/benchmarks/amb/<lane_id>/<provider>-<revision12>/``:

* the raw AMB ``EvalSummary`` JSON, execution identity, constraints file and provenance
  sidecar, self-check output and the run's own sha256 inventory, copied byte for byte and
  re-verified against that inventory;
* ``evidence.json``, the binding record: lane and row identity, the frozen input digest
  (re-derived from the lane file at the executing revision and, unless ``--no-fetch``,
  re-hashed from the pinned fixture URLs), the system revision the row freezes, the full
  execution identity, and a native summary recomputed from the raw per-case results in
  the harness's own shape (``summarize_run``).

The record carries ``authority_effect: none``. It never decides acceptance: that is the
``evidence_history`` entry a reviewer adds to the integration descriptor, whose
``report_binding`` points at ``input.sha256`` and ``system.revision`` in this file.
"""

from __future__ import annotations

import argparse
import ctypes
import errno
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
import urllib.request
from collections import Counter
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO_ROOT / "reference"))

from agentmem_ref.evaluation.registry import get_integration  # noqa: E402
from agentmem_ref.evaluation.same_harness_lane import lane_digest, validate_lane  # noqa: E402

CONTRACT_FAMILY = "agent-memory-same-harness-lane-evidence"
CONTRACT_VERSION = "1.0.0"
RUNTIME_BASELINE_STATES = ("PASS", "TRANSITION")
COPIED_FILES = (
    "execution-identity.json",
    "amb-constraints.txt",
    "amb-constraints-provenance.json",
    "precisionmembench-selfcheck.txt",
    "files.txt",
    "sha256.txt",
)


class ImportError_(RuntimeError):
    pass


def sha256_of(path: Path) -> str:
    return hashlib.sha256(path.read_bytes()).hexdigest()


def control_row(lane: dict) -> dict:
    return next(item for item in lane["systems"] if item["role"] == "control")


def lane_reference_blobs(lane: dict) -> dict[str, str]:
    return {path: blob for path, blob in lane["harness"]["source_blobs"].items() if path.startswith("reference/")}


def runtime_baseline_binding(identity: dict, lane: dict) -> dict | None:
    """Bind the checker state the run recorded to the posture the lane's control row pins (docs/67)."""

    posture = (control_row(lane).get("configuration") or {}).get("runtime_baseline_posture")
    if posture is None:
        return None
    state = identity.get("runtime_baseline_state")
    if state not in posture.get("checker_state_required", list(RUNTIME_BASELINE_STATES)):
        raise ImportError_(f"runtime baseline state {state!r} is not admitted by the lane's posture")
    if identity.get("declaration_blob") != posture["declaration_blob"]:
        raise ImportError_(
            f"executed declaration blob {identity.get('declaration_blob')} != lane-pinned {posture['declaration_blob']}"
        )
    return {
        "state": state,
        "line": identity.get("runtime_baseline_line"),
        "declaration_blob": identity.get("declaration_blob"),
        "declared_successor": posture["declared_successor"],
        "predecessor": posture["predecessor"],
    }


def check_lane_pins(identity: dict, lane: dict) -> None:
    """Refusals keyed on what the lane declares, never on which identity keys happen to exist.

    A lane that pins ``reference/*`` blobs requires the run's ``bridge_blobs`` to equal them; a
    lane whose control row declares a baseline posture requires the run's lane digest to equal
    the digest of the lane as committed at the executing revision. The AMB v1 lane pins no
    reference blob and declares no posture, so both refusals are inert for it.
    """

    pinned = lane_reference_blobs(lane)
    if pinned:
        recorded = identity.get("bridge_blobs")
        if not isinstance(recorded, dict) or any(recorded.get(path) != blob for path, blob in pinned.items()):
            raise ImportError_(f"executed bridge blobs {recorded} do not carry the lane's pinned blobs {pinned}")
    if (control_row(lane).get("configuration") or {}).get("runtime_baseline_posture") is not None:
        if identity.get("lane_digest_sha256") != lane_digest(lane):
            raise ImportError_(
                f"executed lane digest {identity.get('lane_digest_sha256')} != frozen {lane_digest(lane)}"
            )


def read_inventory(payload: bytes) -> dict[str, str]:
    inventory: dict[str, str] = {}
    for line in payload.decode("utf-8").splitlines():
        line = line.strip()
        if not line:
            continue
        digest, _, name = line.partition("  ")
        inventory[name.strip().removeprefix("./")] = digest.strip()
    return inventory


def lane_at_revision(repo_root: Path, lane_file: str, revision: str, *, at_head: bool) -> dict:
    if at_head:
        text = (repo_root / lane_file).read_text(encoding="utf-8")
    else:
        text = subprocess.run(
            ["git", "show", f"{revision}:{lane_file}"], cwd=repo_root, capture_output=True, text=True, check=True
        ).stdout
    return validate_lane(json.loads(text))


def verify_fixtures(lane: dict) -> dict[str, str]:
    combined = hashlib.sha256()
    digests: dict[str, str] = {}
    for fixture in lane["dataset"]["fixtures"]:
        with urllib.request.urlopen(fixture["url"]) as response:  # noqa: S310 - pinned upstream commit URL from the lane
            payload = response.read()
        digest = hashlib.sha256(payload).hexdigest()
        if digest != fixture["sha256"]:
            raise ImportError_(f"fixture {fixture['name']} sha256 {digest} != frozen {fixture['sha256']}")
        digests[fixture["name"]] = digest
        combined.update(payload)
    if combined.hexdigest() != lane["dataset"]["input_sha256"]:
        raise ImportError_(f"combined fixture digest {combined.hexdigest()} != lane input_sha256")
    return digests


def native_summary(summary: dict) -> dict:
    """Recompute the harness's own PrecisionMemBench table from the raw per-case results."""
    results = summary["results"]
    by_type = Counter(r["meta"].get("pass_type") for r in results)
    passed = [r for r in results if r["correct"]]
    passed_by_type = Counter(r["meta"].get("pass_type") for r in passed)
    precision = [v for r in results if (v := r["meta"].get("retrieval_precision")) is not None]
    recall = [v for r in results if (v := r["meta"].get("retrieval_recall")) is not None]
    resolution: Counter = Counter()
    for r in results:
        resolution.update(r["meta"].get("resolution") or {})
    retrieve = [r["retrieve_time_ms"] for r in results if r.get("retrieve_time_ms") is not None]
    return {
        "total_queries": summary["total_queries"],
        "correct": summary["correct"],
        "accuracy": summary["accuracy"],
        "active_passes": passed_by_type["active"],
        "active_total": by_type["active"],
        "structural_passes": passed_by_type["structural"],
        "structural_total": by_type["structural"],
        "trivially_empty_passes": passed_by_type["trivially-empty"],
        "trivially_empty_total": by_type["trivially-empty"],
        "total_passes": len(passed),
        "mean_precision": round(sum(precision) / len(precision), 4) if precision else None,
        "mean_recall": round(sum(recall) / len(recall), 4) if recall else None,
        "id_resolution": dict(resolution.most_common()),
        "mean_retrieve_ms": round(sum(retrieve) / len(retrieve), 2) if retrieve else None,
        "ingestion_time_ms": summary.get("ingestion_time_ms"),
        "ingested_docs": summary.get("ingested_docs"),
        "answer_llm": summary.get("answer_llm"),
        "judge_llm": summary.get("judge_llm"),
        "shape_note": "recomputed from results[].meta exactly as the frozen harness's summarize_run does; active_passes/active_total is the upstream-comparable number",
    }


SIDECAR_NAME = "recall-control.jsonl"
BLANK_QUERY_CONTEXT = "## Retrieved memories (0)"


def row_recall_control(row: dict) -> str:
    """A row's ``recall_control`` mode; absence is the shipped default ``off`` (plan-644-lanes-v4 L6)."""

    return str((row.get("configuration") or {}).get("recall_control", "off"))


def join_recall_control_sidecar(lines: list[str], results: list[dict]) -> dict:
    """Join the bridge's shadow telemetry sidecar to the EvalSummary cases (plan-644-lanes-v4 L9).

    The frozen harness calls ``retrieve()`` exactly once per non-blank-query case, in
    ``results[]`` order at concurrency 1, and never for a blank query. Any count, order or digest
    mismatch refuses the import (a blocked execution, never a score); a blank-query case is
    ``no_recall_executed``, never a zero. Counts are reported, never benchmark authority.
    """

    records = [json.loads(line) for line in lines if line.strip()]
    if [record.get("call_index") for record in records] != list(range(len(records))):
        raise ImportError_("recall-control sidecar call_index is not contiguous from 0")
    for previous, current in zip(records, records[1:]):
        if (previous.get("scope"), previous.get("query_sha256")) == (current.get("scope"), current.get("query_sha256")):
            raise ImportError_(f"recall-control sidecar has adjacent duplicate records at call_index {current['call_index']}")
    asked = [case for case in results if (case.get("query") or "").strip()]
    blank = [case for case in results if not (case.get("query") or "").strip()]
    if len(records) != len(asked):
        raise ImportError_(f"recall-control sidecar has {len(records)} records for {len(asked)} non-blank-query cases")
    for case in blank:
        meta = case.get("meta") or {}
        if (case.get("retrieve_time_ms") != 0.0 or meta.get("relevant_beliefs") or meta.get("retrieved_count") != 0
                or meta.get("resolution") != {} or case.get("context") != BLANK_QUERY_CONTEXT):
            raise ImportError_(f"blank-query case {case.get('query_id')} shows a retrieval")
    stops: dict[str, int] = {}
    statuses: dict[str, int] = {}
    truncating: dict[str, int] = {}
    for record, case in zip(records, asked):
        digest = hashlib.sha256(str(case["query"]).encode("utf-8")).hexdigest()
        if record.get("query_sha256") != digest:
            raise ImportError_(f"recall-control record {record['call_index']} does not match case {case.get('query_id')}")
        block = record.get("recall_control") or {}
        if block.get("authority_effect") != "none" or "elapsed_ms" in (block.get("usage") or {}):
            raise ImportError_(f"recall-control record {record['call_index']} is not an authority-free deterministic record")
        reason = str((block.get("actual_stop") or {}).get("actual_stop_reason"))
        stops[reason] = stops.get(reason, 0) + 1
        status = str((block.get("response") or {}).get("decision_status"))
        statuses[status] = statuses.get(status, 0) + 1
        for route, delta in sorted((block.get("shadow_delta") or {}).items()):
            if delta.get("would_truncate") is True:
                truncating[route] = truncating.get(route, 0) + 1
    return {
        "records": len(records),
        "no_recall_executed_cases": len(blank),
        "actual_stop_reason_counts": dict(sorted(stops.items())),
        "decision_status_counts": dict(sorted(statuses.items())),
        "would_truncate_case_counts": dict(sorted(truncating.items())),
        "authority_effect": "none",
    }


CROSS_FACT_SIDECAR_NAME = "cross-fact.jsonl"
#: The first lane generation whose ``agent-memory`` row must carry the cross-fact sidecar
#: (plan-671-evidence-v5 E2): ``amb-precisionmembench-retrieval-v5`` and later.
CROSS_FACT_FIRST_GENERATION = 5
CROSS_FACT_PROVIDER_KEY = "agent-memory"
CROSS_FACT_RECORD_FIELDS = (
    "call_index",
    "scope",
    "query_sha256",
    "budget",
    "limited_count",
    "limited_document_ids",
    "refusal_counts",
    "returned_document_ids",
    "returned_document_ids_mechanism_off",
)
_GENERATION_RE = re.compile(r"-v(\d+)(?:-|$)")


def lane_generation(lane: dict) -> int:
    """The lane protocol generation (first -vN), not a successor suffix.\n\n    For example ...-retrieval-v7-scope-distinct-v1 is v7, not v1.\n    Older ...-vN lane identities retain the same generation.\n    """

    found = _GENERATION_RE.search(str(lane["lane_id"]))
    return int(found.group(1)) if found else 1


def requires_cross_fact_sidecar(lane: dict, row: dict) -> bool:
    return lane_generation(lane) >= CROSS_FACT_FIRST_GENERATION and row["provider_key"] == CROSS_FACT_PROVIDER_KEY


def join_cross_fact_sidecar(lines: list[str], results: list[dict]) -> dict:
    """Join the bridge 0.4.0 cross-fact sidecar to the EvalSummary cases (plan-671-evidence-v5 E2).

    The join rules are L9's: concurrency 1, ``call_index`` contiguous from 0, no adjacent
    duplicate ``(scope, query_sha256)``, exactly one record per non-blank-query case in
    ``results[]`` order, each ``query_sha256`` the sha256 of its case's query, and none for a
    blank-query case (``retrieved_count == 0``, ``resolution == {}``, the empty context). Any
    mismatch refuses the import. The records are evidence for the E1 attribution check, never
    benchmark authority.
    """

    records = [json.loads(line) for line in lines if line.strip()]
    if [record.get("call_index") for record in records] != list(range(len(records))):
        raise ImportError_("cross-fact sidecar call_index is not contiguous from 0")
    for previous, current in zip(records, records[1:]):
        if (previous.get("scope"), previous.get("query_sha256")) == (current.get("scope"), current.get("query_sha256")):
            raise ImportError_(f"cross-fact sidecar has adjacent duplicate records at call_index {current['call_index']}")
    asked = [case for case in results if (case.get("query") or "").strip()]
    blank = [case for case in results if not (case.get("query") or "").strip()]
    if len(records) != len(asked):
        raise ImportError_(f"cross-fact sidecar has {len(records)} records for {len(asked)} non-blank-query cases")
    for case in blank:
        meta = case.get("meta") or {}
        if meta.get("retrieved_count") != 0 or meta.get("resolution") != {} or case.get("context") != BLANK_QUERY_CONTEXT:
            raise ImportError_(f"blank-query case {case.get('query_id')} shows a retrieval")
    refusals: dict[str, int] = {}
    for record, case in zip(records, asked):
        if set(record) != set(CROSS_FACT_RECORD_FIELDS):
            raise ImportError_(f"cross-fact record {record.get('call_index')} does not carry exactly the bridge 0.4.0 fields")
        digest = hashlib.sha256(str(case["query"]).encode("utf-8")).hexdigest()
        if record["query_sha256"] != digest:
            raise ImportError_(f"cross-fact record {record['call_index']} does not match case {case.get('query_id')}")
        limited = record["limited_count"]
        if not isinstance(limited, int) or limited < 0 or len(record["limited_document_ids"] or []) != limited:
            raise ImportError_(f"cross-fact record {record['call_index']} limited_count is malformed")
        if (record["returned_document_ids_mechanism_off"] is None) != (limited == 0):
            raise ImportError_(
                f"cross-fact record {record['call_index']} returned_document_ids_mechanism_off must be null exactly when limited_count is 0"
            )
        for reason, count in (record["refusal_counts"] or {}).items():
            refusals[str(reason)] = refusals.get(str(reason), 0) + int(count)
    return {
        "records": len(records),
        "no_recall_executed_cases": len(blank),
        "cases_with_limited": sum(1 for record in records if record["limited_count"] > 0),
        "limited_total": sum(record["limited_count"] for record in records),
        "refusal_counts": dict(sorted(refusals.items())),
        "authority_effect": "none",
    }


def find_artifact_dirs(runs_dir: Path) -> list[tuple[str, Path]]:
    found: list[tuple[str, Path]] = []
    for identity in sorted(runs_dir.rglob("execution-identity.json")):
        run_id = identity.relative_to(runs_dir).parts[0]
        found.append((run_id, identity.parent))
    if not found:
        raise ImportError_(f"no execution-identity.json under {runs_dir}")
    return found


def publish_directory_no_replace(source: Path, target: Path) -> None:
    """Atomically publish a verified directory without replacing any target.

    On Linux, plain Path.rename() silently replaces an existing *empty* target
    directory, even after an existence check. That is not an immutable import.
    The kernel's RENAME_NOREPLACE is mandatory here; unsupported hosts fail
    closed instead of falling back to the racy check-then-rename sequence.
    """
    if sys.platform == "linux":
        try:
            renameat2 = ctypes.CDLL(None, use_errno=True).renameat2
        except (AttributeError, OSError) as exc:
            raise ImportError_("atomic no-replace directory publication is unavailable") from exc
        renameat2.argtypes = (
            ctypes.c_int, ctypes.c_char_p, ctypes.c_int, ctypes.c_char_p, ctypes.c_uint
        )
        renameat2.restype = ctypes.c_int
        # AT_FDCWD=-100; RENAME_NOREPLACE=1 (Linux renameat2).
        result = renameat2(-100, os.fsencode(source), -100, os.fsencode(target), 1)
        if result != 0:
            error = ctypes.get_errno()
            if error == errno.EEXIST:
                raise ImportError_(f"import destination already exists; evidence is immutable: {target}")
            raise ImportError_(f"cannot atomically publish import {target}: errno {error}")
        return
    if os.name == "nt":
        # Windows os.rename refuses any pre-existing destination.
        try:
            source.rename(target)
        except FileExistsError as exc:
            raise ImportError_(f"import destination already exists; evidence is immutable: {target}") from exc
        except OSError as exc:
            raise ImportError_(f"cannot atomically publish import {target}: {exc}") from exc
        return
    raise ImportError_("atomic no-replace directory publication is unsupported on this host")


def import_artifact(run_id: str, artifact_dir: Path, *, repo_root: Path, output_root: Path, fetch: bool, lane_at_head: bool) -> Path:
    identity_bytes = (artifact_dir / "execution-identity.json").read_bytes()
    identity = json.loads(identity_bytes.decode("utf-8"))
    if str(identity.get("workflow_run_id")) != str(run_id):
        raise ImportError_(f"identity workflow_run_id {identity.get('workflow_run_id')} != directory run id {run_id}")
    if not identity.get("lane_id"):
        raise ImportError_(f"run {run_id} did not execute a lane (lane_id is null)")
    if identity.get("full_selection") is not True or identity.get("amb_pmb_return_cap") is not None:
        raise ImportError_(f"run {run_id} is not a full-selection, uncapped lane execution")
    if identity.get("mode") != "retrieval" or identity.get("answer_model") or identity.get("judge_model"):
        raise ImportError_(f"run {run_id} is not a retrieval-mode, model-free execution")

    lane_file = identity["lane_file"]
    revision = identity["agent_memory_revision"]
    lane = lane_at_revision(repo_root, lane_file, revision, at_head=lane_at_head)
    if lane["lane_id"] != identity["lane_id"]:
        raise ImportError_(f"lane id {lane['lane_id']} != identity {identity['lane_id']}")
    if lane["harness"]["revision"] != identity["amb_revision"]:
        raise ImportError_(f"lane harness revision != executed AMB revision {identity['amb_revision']}")
    row = next((item for item in lane["systems"] if item["provider_key"] == identity["memory"]), None)
    if row is None:
        raise ImportError_(f"lane has no row for provider {identity['memory']}")
    if identity.get("harness_constraints") is None:
        raise ImportError_(f"run {run_id} carries no harness lock provenance")
    if identity["harness_constraints"]["uv_lock_git_blob"] != lane["execution"]["environment"]["harness_lock"]["git_blob"]:
        raise ImportError_("executed harness lock blob differs from the lane's recorded lock")
    check_lane_pins(identity, lane)
    runtime_baseline = runtime_baseline_binding(identity, lane)

    inventory_bytes = (artifact_dir / "sha256.txt").read_bytes()
    inventory = read_inventory(inventory_bytes)
    summaries = sorted(artifact_dir.glob("precisionmembench/*/retrieval/single-turn.json"))
    if len(summaries) != 1:
        raise ImportError_(f"expected exactly one EvalSummary in {artifact_dir}, found {len(summaries)}")
    summary_path = summaries[0]

    final_destination = output_root / lane["lane_id"] / f"{identity['memory']}-{revision[:12]}"
    parent = final_destination.parent
    parent.mkdir(parents=True, exist_ok=True)
    if final_destination.exists() or final_destination.is_symlink():
        raise ImportError_(f"import destination already exists; evidence is immutable: {final_destination}")

    # Atomic cross-process claim: only one importer can publish a row/revision.
    # A stranded claim after interruption refuses future imports until examined.
    claim = parent / f".{final_destination.name}.import-claim"
    try:
        claim.mkdir()
    except FileExistsError as exc:
        raise ImportError_(f"import destination already claimed: {final_destination}") from exc
    try:
        if final_destination.exists() or final_destination.is_symlink():
            raise ImportError_(f"import destination already exists; evidence is immutable: {final_destination}")
        stage = Path(tempfile.mkdtemp(prefix=f".{final_destination.name}.stage-", dir=parent))
        try:
            destination = stage
            files: dict[str, str] = {}
            for name in COPIED_FILES:
                source = artifact_dir / name
                if not source.is_file():
                    raise ImportError_(f"artifact {artifact_dir} lacks {name}")
                shutil.copyfile(source, destination / name)
                files[name] = sha256_of(destination / name)
            shutil.copyfile(summary_path, destination / "single-turn.json")
            files["single-turn.json"] = sha256_of(destination / "single-turn.json")

            # The identity and inventory drive validation before copying. Bind those exact
            # snapshots to the staged files so a changing artifact cannot publish a record
            # describing different execution bytes or a different checksum inventory.
            if files["execution-identity.json"] != hashlib.sha256(identity_bytes).hexdigest():
                raise ImportError_("execution identity changed during import")
            if files["sha256.txt"] != hashlib.sha256(inventory_bytes).hexdigest():
                raise ImportError_("run inventory changed during import")

            # Re-verify every copied byte against the same snapshotted inventory. sha256.txt
            # does not list itself; the snapshot check above binds its exact staged bytes.
            summary_rel = str(summary_path.relative_to(artifact_dir))
            expected = {name: inventory.get(name) for name in COPIED_FILES if name != "sha256.txt"}
            expected["single-turn.json"] = inventory.get(summary_rel)
            for name, digest in expected.items():
                if digest is None:
                    raise ImportError_(f"run inventory does not list {name}")
                if digest != files[name]:
                    raise ImportError_(f"{name}: copied digest {files[name]} != inventory {digest}")

            summary = json.loads((destination / "single-turn.json").read_text(encoding="utf-8"))
            sidecar_source = artifact_dir / SIDECAR_NAME
            recall_control_sidecar = None
            if row_recall_control(row) == "shadow":
                if not sidecar_source.is_file():
                    raise ImportError_(f"shadow row {row['row_id']} artifact lacks {SIDECAR_NAME}")
                shutil.copyfile(sidecar_source, destination / SIDECAR_NAME)
                files[SIDECAR_NAME] = sha256_of(destination / SIDECAR_NAME)
                if inventory.get(SIDECAR_NAME) != files[SIDECAR_NAME]:
                    raise ImportError_(f"{SIDECAR_NAME}: copied digest {files[SIDECAR_NAME]} != inventory {inventory.get(SIDECAR_NAME)}")
                joined = join_recall_control_sidecar(
                    (destination / SIDECAR_NAME).read_text(encoding="utf-8").splitlines(), summary.get("results") or []
                )
                recall_control_sidecar = {"file": SIDECAR_NAME, "sha256": files[SIDECAR_NAME], **joined}
            elif sidecar_source.exists():
                raise ImportError_(f"row {row['row_id']} runs recall_control off but the artifact carries {SIDECAR_NAME}")
            cross_fact_source = artifact_dir / CROSS_FACT_SIDECAR_NAME
            cross_fact_sidecar = None
            if requires_cross_fact_sidecar(lane, row):
                if not cross_fact_source.is_file():
                    raise ImportError_(f"row {row['row_id']} of {lane['lane_id']} artifact lacks {CROSS_FACT_SIDECAR_NAME}")
                shutil.copyfile(cross_fact_source, destination / CROSS_FACT_SIDECAR_NAME)
                files[CROSS_FACT_SIDECAR_NAME] = sha256_of(destination / CROSS_FACT_SIDECAR_NAME)
                if inventory.get(CROSS_FACT_SIDECAR_NAME) != files[CROSS_FACT_SIDECAR_NAME]:
                    raise ImportError_(
                        f"{CROSS_FACT_SIDECAR_NAME}: copied digest {files[CROSS_FACT_SIDECAR_NAME]} != inventory {inventory.get(CROSS_FACT_SIDECAR_NAME)}"
                    )
                joined = join_cross_fact_sidecar(
                    (destination / CROSS_FACT_SIDECAR_NAME).read_text(encoding="utf-8").splitlines(), summary.get("results") or []
                )
                cross_fact_sidecar = {"file": CROSS_FACT_SIDECAR_NAME, "sha256": files[CROSS_FACT_SIDECAR_NAME], **joined}
            elif cross_fact_source.exists():
                raise ImportError_(f"row {row['row_id']} of {lane['lane_id']} does not declare {CROSS_FACT_SIDECAR_NAME} but the artifact carries it")
            if summary.get("memory_provider") != identity["memory"] or summary.get("mode") != "retrieval":
                raise ImportError_("EvalSummary provider/mode do not match the execution identity")
            if summary.get("total_queries") != lane["dataset"]["query_count"]:
                raise ImportError_(f"EvalSummary total_queries {summary.get('total_queries')} != lane query_count {lane['dataset']['query_count']}")

            if row["source"]["kind"] == "repository_runtime":
                system_revision = revision
            else:
                system_revision = row["source"]["revision"]
            integration = get_integration(lane["benchmark_integration"])
            corpus_classes = integration["input_contract"]["corpus_classes"]
            if len(corpus_classes) != 1:
                raise ImportError_(f"integration {lane['benchmark_integration']} declares {len(corpus_classes)} corpus classes; the evidence record needs exactly one")
            fixture_digests = verify_fixtures(lane) if fetch else {f["name"]: f["sha256"] for f in lane["dataset"]["fixtures"]}

            record = {
                "contract_family": CONTRACT_FAMILY,
                "contract_version": CONTRACT_VERSION,
                "evidence_class": "same_harness_external_candidate",
                "lane_id": lane["lane_id"],
                "lane_file": lane_file,
                "lane_digest_at_execution": lane_digest(lane),
                "row": {
                    "row_id": row["row_id"],
                    "system_id": row["system_id"],
                    "display_name": row["display_name"],
                    "role": row["role"],
                    "provider_key": row["provider_key"],
                    "inference_posture": row.get("inference_posture"),
                },
                "system": {
                    "id": row["system_id"],
                    "revision": system_revision,
                    "revision_rule": row["source"]["revision_rule"],
                    "source_kind": row["source"]["kind"],
                    "resolved_packages": identity.get("resolved_packages"),
                    "mem0_optional_components": identity.get("mem0_optional_components"),
                    "runtime_baseline": runtime_baseline,
                },
                "input": {
                    "sha256": lane["dataset"]["input_sha256"],
                    "corpus_class": corpus_classes[0],
                    "dataset_revision": f"{lane['dataset']['upstream']['repository']}@{lane['dataset']['upstream']['revision']}",
                    "fixtures": fixture_digests,
                    "verified_by": "re-hashed from the pinned fixture URLs at import" if fetch else "lane record only (import ran with --no-fetch)",
                    "query_count": lane["dataset"]["query_count"],
                    "selection_id": lane["selection"]["selection_id"],
                },
                "execution": identity,
                "workflow_run": {
                    "id": str(run_id),
                    "url": f"https://github.com/MythologIQ-Labs-LLC/agent-memory/actions/runs/{run_id}",
                    "artifact_directory": artifact_dir.name,
                },
                "native_summary": native_summary(summary),
                "recall_control_sidecar": recall_control_sidecar,
                "cross_fact_sidecar": cross_fact_sidecar,
                "files": files,
                "authority_effect": "none",
            }
            (destination / "evidence.json").write_text(json.dumps(record, indent=2, sort_keys=True) + "\n", encoding="utf-8")

            if final_destination.exists() or final_destination.is_symlink():
                raise ImportError_(f"import destination already exists; evidence is immutable: {final_destination}")
            # The publication primitive itself refuses replacement, including
            # a target created between the last check and this operation.
            publish_directory_no_replace(stage, final_destination)
        finally:
            shutil.rmtree(stage, ignore_errors=True)
    finally:
        claim.rmdir()
    return final_destination


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--runs-dir", required=True, type=Path, help="directory holding <run_id>/<artifact-name>/... as gh run download lays it out")
    parser.add_argument("--repo-root", type=Path, default=REPO_ROOT)
    parser.add_argument("--output-root", type=Path, default=None, help="defaults to <repo-root>/reports/benchmarks/amb")
    parser.add_argument("--no-fetch", action="store_true", help="do not re-download the fixtures to re-verify the input digest")
    parser.add_argument("--lane-at-head", action="store_true", help="read the lane file from the working tree instead of the executing revision")
    args = parser.parse_args(argv)
    repo_root = args.repo_root.resolve()
    output_root = (args.output_root or repo_root / "reports" / "benchmarks" / "amb").resolve()
    written = []
    for run_id, artifact_dir in find_artifact_dirs(args.runs_dir.resolve()):
        destination = import_artifact(
            run_id, artifact_dir, repo_root=repo_root, output_root=output_root, fetch=not args.no_fetch, lane_at_head=args.lane_at_head
        )
        record = json.loads((destination / "evidence.json").read_text(encoding="utf-8"))
        written.append({"run_id": run_id, "destination": str(destination.relative_to(repo_root)) if destination.is_relative_to(repo_root) else str(destination), "row_id": record["row"]["row_id"], "native_summary": record["native_summary"]})
    print(json.dumps(written, indent=2))
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except ImportError_ as exc:
        print(f"refused: {exc}", file=sys.stderr)
        sys.exit(2)

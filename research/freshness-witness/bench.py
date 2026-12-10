"""Latency, storage and recovery measurements for the freshness-witness prototype (research only).

    python bench.py --runtime-root /path/to/v6 --output bench.json [--n 200]
"""
from __future__ import annotations

import argparse
import json
import os
import platform
import sqlite3
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

HERE = Path(__file__).resolve().parent
sys.path.insert(0, str(HERE))

from witness_prototype import (
    WitnessConfig,
    WitnessedMemory,
    observe_commitment,
)

EXPECTED_REVISION = "e98e6e7b776aa2dd680e84f3ed4773ad2afa4ae1"
TENANT, ACTOR = "tenant:fw-bench", "agent:fw-bench"


def pct(values, p):
    values = sorted(values)
    if not values:
        return None
    k = max(0, min(len(values) - 1, round(p / 100 * (len(values) - 1))))
    return values[k]


def stats(values):
    return {"n": len(values), "p50_ms": round(pct(values, 50) * 1000, 3), "p95_ms": round(pct(values, 95) * 1000, 3),
            "max_ms": round(max(values) * 1000, 3), "mean_ms": round(statistics.fmean(values) * 1000, 3)}


def dir_bytes(path: Path) -> int:
    return sum(p.stat().st_size for p in path.rglob("*") if p.is_file()) if path.exists() else 0


def bench_mode(AgentMemory, mode: str, n: int, root: Path) -> dict:
    store = root / "store"
    config = WitnessConfig(mode=mode, witness_root=(root / "witness-outside") if mode.startswith("out") else None)
    remember_t, recall_t, forget_t = [], [], []
    with WitnessedMemory.open(AgentMemory, store, tenant=TENANT, actor_id=ACTOR, config=config) as wm:
        for i in range(n):
            t0 = time.perf_counter(); wm.remember(f"memory:m{i}", f"bench fact number {i} token{i}"); remember_t.append(time.perf_counter() - t0)
        for i in range(n):
            t0 = time.perf_counter(); wm.recall(f"token{i}", logical_memory_refs=(f"memory:m{i}",), budget=3); recall_t.append(time.perf_counter() - t0)
        for i in range(0, n, 4):
            t0 = time.perf_counter(); wm.forget(f"memory:m{i}"); forget_t.append(time.perf_counter() - t0)
    opens = []
    for _ in range(10):
        t0 = time.perf_counter()
        with WitnessedMemory.open(AgentMemory, store, tenant=TENANT, actor_id=ACTOR, config=config):
            pass
        opens.append(time.perf_counter() - t0)
    # recovery of an interrupted witness update (store ahead by one)
    roll_forward = None
    if mode != "none":
        with WitnessedMemory.open(AgentMemory, store, tenant=TENANT, actor_id=ACTOR, config=config) as wm:
            wm.memory.remember("memory:unwitnessed", "crash before witness update")
        t0 = time.perf_counter()
        with WitnessedMemory.open(AgentMemory, store, tenant=TENANT, actor_id=ACTOR, config=config) as wm:
            roll_forward = {"outcome": wm.open_report.outcome, "seconds": round(time.perf_counter() - t0, 4)}
    commitment = observe_commitment(store)
    witness_bytes = 0
    if mode == "in_store":
        witness_bytes = dir_bytes(store / "witness")
    elif mode.startswith("out"):
        witness_bytes = dir_bytes(root / "witness-outside")
    return {
        "mode": mode, "ops": n, "generations": commitment.generation,
        "remember": stats(remember_t), "recall": stats(recall_t), "forget": stats(forget_t), "open": stats(opens),
        "roll_forward_recovery": roll_forward,
        "store_bytes": dir_bytes(store) - (dir_bytes(store / "witness") if mode == "in_store" else 0),
        "witness_bytes": witness_bytes,
        "witness_bytes_per_generation": round(witness_bytes / max(1, commitment.generation), 1),
    }


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-root", type=Path, default=None)
    parser.add_argument("--output", type=Path, required=True)
    parser.add_argument("--n", type=int, default=200)
    args = parser.parse_args()
    if args.runtime_root is not None:
        rev = subprocess.check_output(["git", "-C", str(args.runtime_root), "rev-parse", "HEAD"], text=True).strip()
        if rev != EXPECTED_REVISION:
            raise SystemExit(f"runtime root is at {rev}, expected {EXPECTED_REVISION}")
        sys.path.insert(0, str(args.runtime_root / "reference"))
    sys.dont_write_bytecode = True
    import agentmem_ref
    from agentmem_ref import AgentMemory
    report = {"evidence_class": "exploratory_research_prototype_measurement", "authority_effect": "none",
              "runtime_revision": EXPECTED_REVISION, "runtime_import_origin": str(Path(agentmem_ref.__file__).resolve()),
              "python": sys.version, "sqlite": sqlite3.sqlite_version, "platform": platform.platform(),
              "cpu_count": os.cpu_count(), "modes": []}
    for mode in ("none", "in_store", "out_file", "out_sqlite"):
        with tempfile.TemporaryDirectory(prefix=f"fw-bench-{mode}-") as tmp:
            report["modes"].append(bench_mode(AgentMemory, mode, args.n, Path(tmp)))
    args.output.write_text(json.dumps(report, indent=1) + "\n", encoding="utf-8")
    for m in report["modes"]:
        print(f"{m['mode']:10s} remember p50 {m['remember']['p50_ms']:7.3f}ms  recall p50 {m['recall']['p50_ms']:7.3f}ms  "
              f"forget p50 {m['forget']['p50_ms']:7.3f}ms  open p50 {m['open']['p50_ms']:7.3f}ms  witness {m['witness_bytes']}B "
              f"({m['witness_bytes_per_generation']} B/gen)  store {m['store_bytes']}B  rollfwd {m['roll_forward_recovery']}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

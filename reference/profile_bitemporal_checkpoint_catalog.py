"""#833 bounded synthetic profiling of the evaluation-only checkpoint catalog.

Measures Python allocations attributable to explicit fixture captures and local
oracle scans, not any production substrate, historical index, query path,
durable storage, or authorization mechanism.
"""
from __future__ import annotations

import argparse
import gc
import json
import platform
import statistics
import time
import tracemalloc

from qualify_bitemporal_checkpoint import Checkpoint, CheckpointCatalog, DeclaredWindow

START, END, TARGET = "2026-01-01T00:00:00Z", "2026-02-01T00:00:00Z", "2026-01-15T00:00:00Z"


def profile(size: int, captures: int, samples: int) -> dict:
    """Exercise exact checkpoint capture and bounded validity evaluation."""
    if size < captures or captures < 1 or samples < 1:
        raise ValueError("profile requires at least one reference per capture and one query sample")
    names = tuple(f"fixture-{index:05}" for index in range(size))
    windows = {name: DeclaredWindow(START, END) for name in names}
    cohort = frozenset(names)
    counts = [size * (index + 1) // captures for index in range(captures)]

    def build():
        catalog, keys = CheckpointCatalog(), []
        for generation, count in enumerate(counts, 1):
            keys.append(catalog.record(Checkpoint(
                generation, f"fixture-substrate-{generation}", f"fixture-governance-{generation}",
                frozenset(names[:count])), windows))
        return catalog, keys

    # Timings are separate from tracemalloc to avoid timing its instrumentation.
    begin = time.perf_counter_ns()
    catalog, keys = build()
    record_time = time.perf_counter_ns() - begin

    def measure_query(key, expected_count):
        samples_ns = []
        for _ in range(samples):
            before = time.perf_counter_ns()
            result = catalog.evaluate_at(key, TARGET, present_fixture_refs=cohort)
            samples_ns.append(time.perf_counter_ns() - before)
            if result["status"] != "matches" or len(result["matches"]) != expected_count:
                raise AssertionError("synthetic fixture result was not exact")
        return {"median_ns": statistics.median(samples_ns),
                "p95_ns": sorted(samples_ns)[(95 * len(samples_ns) - 1) // 100]}

    earliest = measure_query(keys[0], counts[0])
    latest = measure_query(keys[-1], counts[-1])
    del catalog, keys
    gc.collect()
    # Input windows/names are already built; only catalog capture allocations
    # and returned capture identities are measured here. This is not process RSS.
    tracemalloc.start()
    try:
        baseline, _ = tracemalloc.get_traced_memory()
        catalog, keys = build()
        current, peak = tracemalloc.get_traced_memory()
    finally:
        tracemalloc.stop()
    return {
        "references": size, "captures": captures, "query_samples_per_checkpoint": samples,
        "captured_membership_entries": sum(counts), "captured_window_entries": sum(counts),
        "capture_total_ns": record_time,
        "earliest_reference_count": counts[0], "earliest_query": earliest,
        "latest_reference_count": counts[-1], "latest_query": latest,
        "retained_python_bytes_delta": current - baseline,
        "peak_python_bytes_delta": peak - baseline,
    }


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--sizes", nargs="+", type=int, default=[64, 256, 1024])
    parser.add_argument("--captures", type=int, default=8)
    parser.add_argument("--samples", type=int, default=100)
    args = parser.parse_args()
    print(json.dumps({
        "profile_type": "local_synthetic_checkpoint_catalog_only",
        "python": platform.python_version(),
        "authority_effect": "none", "persisted_storage_measured": False,
        "results": [profile(size, args.captures, args.samples) for size in args.sizes],
    }, sort_keys=True, indent=2))


if __name__ == "__main__":
    main()

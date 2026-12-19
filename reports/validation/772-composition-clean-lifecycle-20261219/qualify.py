"""Bounded, synthetic, actual governed API diagnostic for #772.

Use from a verified repository checkout, with its pinned reference environment:
  PYTHONPATH=reference python qualify.py --profile sqlite --count 10000
  PYTHONPATH=reference python qualify.py --profile composition --count 1000
No real data or external inference. No runtime or policy mutations.
"""
import argparse
import cProfile
import importlib.metadata
import io
import json
from pathlib import Path
import pstats
import sqlite3
import subprocess
import sys
import tempfile
import time

def describe_profile(prof):
    stats = pstats.Stats(prof, stream=io.StringIO()).strip_dirs().sort_stats("cumulative")
    return [
        {"function": f"{key[0]}:{key[1]}:{key[2]}", "calls": row[1],
         "self_seconds": round(row[2], 6), "cum_seconds": round(row[3], 6)}
        for key, row in sorted(stats.stats.items(), key=lambda entry: -entry[1][3])[:15]
    ]

def timed(func):
    wall, cpu = time.perf_counter(), time.process_time()
    value = func()
    return value, {"wall_seconds": round(time.perf_counter() - wall, 6),
                   "cpu_seconds": round(time.process_time() - cpu, 6)}

def sqlite_profile(path, n):
    from agentmem_ref.api.surface import AgentMemory
    def open_memory():
        return AgentMemory.open(path / "memory.sqlite", semantic_retrieval="off", recall_control="off")
    memory = open_memory()
    def write(i):
        record = memory.remember(f"memory:note-{i}", f"Routine synthetic notebook entry number {i}.")
        assert record["committed"] and record["receipt"] and record["fact_uuid"], i
        return record["fact_uuid"]
    def reopen():
        nonlocal memory
        memory.close()
        memory = open_memory()
    def check(i, expected):
        record = memory.history(f"memory:note-{i}")["history"]
        assert record["state_version"] == 1 and record["current_fact_uuid"] == expected and not record["tombstoned"], i
    def finish():
        memory.close()
    return write, reopen, check, finish

def composition_profile(path, n):
    from agentmem_ref import policy
    from agentmem_ref.runtime_composition import ConfiguredCompositionRuntime
    from agentmem_ref.runtime.configured_restart import ConfigBoundRestartRuntime
    from agentmem_ref.runtime_config import validate_runtime_configuration
    config = Path("reference/fixtures/runtime-configuration/reference-composed-runtime.json")
    plan = validate_runtime_configuration(json.loads(config.read_text(encoding="utf-8")))
    tenant, project = "tenant-acme", "project-alpha"
    runtime = ConfiguredCompositionRuntime.create(path, tenant=tenant, plan=plan)
    def write(i):
        proposal = policy.Proposal(
            proposal_id=f"proposal:{i}", actor_id="agent:composition-test", charter_version="charter-v1",
            target_reference=f"memory:note-{i}", target_class=policy.M2, scope=tenant, operation="promotion",
            current_strength="observed", proposed_strength="promoted", downstream_authority=policy.A1,
            reversibility="reversible", risk_class="low", evidence_refs=(f"evidence:{i}",), state_snapshot="",
            tenant_ref=tenant, isolation_domain_refs=(tenant, project), required_isolation_domain_refs=(project,),
            project_ref=project, purpose="deployment-planning")
        result = runtime.retain(proposal, f"Routine synthetic notebook entry number {i}.")
        assert result.committed and result.fact_uuid and result.receipt, i
        return result.fact_uuid
    def reopen():
        nonlocal runtime
        # No close method on this JSON profile. Instantiate new components from durable checkpoints.
        runtime = ConfiguredCompositionRuntime(durable_runtime=ConfigBoundRestartRuntime.recover(path, plan=plan), plan=plan)
    def check(i, expected):
        target = f"memory:note-{i}"
        assert runtime.adapter.state_version(target) == 1 and runtime.adapter.current_fact_uuid(target) == expected, i
    def finish():
        pass
    return write, reopen, check, finish

def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--profile", choices=["sqlite", "composition"], required=True)
    parser.add_argument("--count", type=int, choices=[20, 1000, 3000, 10000], required=True)
    parser.add_argument("--midpoint", action="store_true")
    args = parser.parse_args()
    revision = subprocess.check_output(["git", "rev-parse", "HEAD"], text=True).strip()
    profile = {"revision": revision, "python": sys.version.split()[0], "sqlite": sqlite3.sqlite_version,
               "requirements": {k: importlib.metadata.version(k) for k in ("jsonschema", "cryptography", "agent-manifest", "agentrust-trace", "rfc8785", "pyyaml")},
               "profile": args.profile, "count": args.count, "midpoint_reopen": args.midpoint,
               "host_exclusive": False, "authority_effect": "none", "segments": [], "write_profiles": []}
    with tempfile.TemporaryDirectory() as tmp:
        write, reopen, check, finish = (sqlite_profile if args.profile == "sqlite" else composition_profile)(Path(tmp), args.count)
        refs = []
        granularity = max(1, args.count // (10 if args.count == 10000 else 4))
        # Per-operation profiler enabled only for one first and last write; timings include that overhead.
        for start in range(0, args.count, granularity):
            def batch():
                for i in range(start, min(start + granularity, args.count)):
                    if i in (0, args.count - 1):
                        prof = cProfile.Profile()
                        refs.append(prof.runcall(write, i))
                        profile["write_profiles"].append({"record": i, "top": describe_profile(prof)})
                    else:
                        refs.append(write(i))
            _, segment = timed(batch)
            segment["end"] = min(start + granularity, args.count)
            profile["segments"].append(segment)
            print(json.dumps({"write_segment": segment}), flush=True)
            if args.midpoint and segment["end"] == args.count // 2:
                _, profile["midpoint_recovery"] = timed(reopen)
        _, profile["final_recovery"] = timed(reopen)
        profile["verification_segments"] = []
        for start in range(0, args.count, granularity):
            def verify():
                for i in range(start, min(start + granularity, args.count)):
                    if i in (0, args.count - 1):
                        prof = cProfile.Profile()
                        prof.runcall(check, i, refs[i])
                        profile.setdefault("verification_profiles", []).append({"record": i, "top": describe_profile(prof)})
                    else:
                        check(i, refs[i])
            _, segment = timed(verify)
            segment["end"] = min(start + granularity, args.count)
            profile["verification_segments"].append(segment)
            print(json.dumps({"verification_segment": segment}), flush=True)
        finish()
        profile["confirmed_after_final_recovery"] = args.count
        # Real store footprint across all files; no handle-path-only size claim.
        profile["all_files_bytes"] = sum(p.stat().st_size for p in Path(tmp).rglob("*") if p.is_file())
    print(json.dumps(profile, sort_keys=True), flush=True)

if __name__ == "__main__":
    main()

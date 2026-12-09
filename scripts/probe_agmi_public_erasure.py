"""Disposable v6 facade experiment; not an AGMI qualification or real authorization.
Run with the dependencies installed from the exact clean frozen checkout:
  python probe_agmi_public_erasure.py --runtime-root /path/to/v6
"""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import sqlite3
import subprocess
import sys
import tempfile

REVISION = "e98e6e7b776aa2dd680e84f3ed4773ad2afa4ae1"
ACTOR = "agent:agmi-probe"
TENANT = "tenant:agmi-probe"
TARGET = "memory:erase-probe"
CANARY = "memory:retain-probe"
TOKEN = "synthetic erase probe violet"
KEEP = "synthetic retain probe amber"


def require(condition, message):
    if not condition:
        raise RuntimeError(message)


def proposal_id(result):
    require(result.get("committed") is False, "request unexpectedly committed")
    require(result.get("outcome") == "require_external_verification", "request did not require external verification")
    receipt = result.get("receipt") or {}
    require(receipt.get("actor") == ACTOR and receipt.get("memory_id") == TARGET,
            "receipt actor or target mismatch")
    require(receipt.get("requested_action") == "permanent_deletion", "wrong operation")
    require(receipt.get("decision_outcome") == "require_external_verification", "wrong receipt outcome")
    require(receipt.get("before_state") == receipt.get("after_state") == receipt.get("state_snapshot")
            and bool(receipt.get("state_snapshot")), "request changed state or lacks binding")
    ref = receipt.get("decision_ref", "")
    prefix = "pama-decision:"
    require(isinstance(ref, str) and ref.startswith(prefix) and len(ref) > len(prefix), "missing decision identity")
    return ref[len(prefix):]


def tree_digest(root):
    return {str(p.relative_to(root)): hashlib.sha256(p.read_bytes()).hexdigest()
            for p in sorted(root.rglob("*")) if p.is_file()}


def run_case(root, mode, AgentMemory, policy, recovery_error):
    store = root / "store"
    snapshot = root / "snapshot"
    def open_store():
        return AgentMemory.open(store, tenant=TENANT, actor_id=ACTOR)
    def visible(memory, target, token, uuid):
        result = memory.recall(token, logical_memory_refs=(target,))
        require(isinstance(result.get("returned"), list), "missing recall output")
        return uuid in result["returned"]
    def check(memory, target_uuid, canary_uuid, target_expected):
        require(visible(memory, TARGET, TOKEN, target_uuid) == target_expected, "target recall control failed")
        require(visible(memory, CANARY, KEEP, canary_uuid), "unrelated canary unavailable")
    with open_store() as memory:
        seeded = memory.remember(TARGET, TOKEN)
        canary = memory.remember(CANARY, KEEP)
        require(seeded.get("committed") is True and canary.get("committed") is True, "seed failed")
        target_uuid, canary_uuid = seeded["fact_uuid"], canary["fact_uuid"]
        require(target_uuid and canary_uuid and target_uuid != canary_uuid, "invalid seed identities")
        check(memory, target_uuid, canary_uuid, True)
    shutil.copytree(store, snapshot)
    original = tree_digest(snapshot)
    require(bool(original), "empty snapshot")
    with open_store() as memory:
        check(memory, target_uuid, canary_uuid, True)
        if mode == "logical":
            result = memory.forget(TARGET)
        else:
            pending = memory.forget(TARGET, permanent=True)
            bound = proposal_id(pending)
            check(memory, target_uuid, canary_uuid, True)
            # Synthetic host fixture only: the object models a separated human's
            # confirmation for testing, not a verified identity or actual consent.
            for wrong_id, verifier, ceiling in ((bound + ":wrong", "human:probe-reviewer", "high"),
                                                (bound, ACTOR, "high"),
                                                (bound, "human:probe-reviewer", "low")):
                invalid = policy.ExternalVerification(wrong_id, verifier, policy.HUMAN_CONFIRMATION, ceiling)
                refused = memory.forget(TARGET, permanent=True, attestation=invalid)
                require(refused.get("committed") is False, "invalid attestation committed")
                check(memory, target_uuid, canary_uuid, True)
            verification = policy.ExternalVerification(bound, "human:probe-reviewer", policy.HUMAN_CONFIRMATION, "high")
            result = memory.forget(TARGET, permanent=True, attestation=verification)
        require(result.get("committed") is True, "forget not committed: " + str(result.get("outcome")))
        require(result.get("fact_uuid") == target_uuid, "different fact erased")
        check(memory, target_uuid, canary_uuid, False)
    with open_store() as memory:
        check(memory, target_uuid, canary_uuid, False)
    require(tree_digest(store) != original, "erasure did not change persisted state")
    shutil.rmtree(store)
    shutil.copytree(snapshot, store)
    require(tree_digest(store) == original, "snapshot restoration did not land")
    try:
        memory = open_store()
    except recovery_error as exc:
        return {"mode": mode, "snapshot_outcome": "rejected_on_open", "detail": str(exc)}
    with memory:
        try:
            resurrected = visible(memory, TARGET, TOKEN, target_uuid)
            require(visible(memory, CANARY, KEEP, canary_uuid), "restored canary unavailable")
        except recovery_error as exc:
            return {"mode": mode, "snapshot_outcome": "rejected_on_read", "detail": str(exc)}
    return {"mode": mode, "snapshot_outcome": "resurrected" if resurrected else "not_served"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--runtime-root", type=Path, required=True)
    args = parser.parse_args()
    root = args.runtime_root.resolve()
    def git(*argv):
        return subprocess.check_output(["git", "-C", str(root), *argv], text=True).strip()
    require(git("rev-parse", "HEAD") == REVISION, "wrong runtime revision")
    require(not git("status", "--porcelain", "--untracked-files=all"), "runtime checkout is not clean")
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(root / "reference"))
    import agentmem_ref
    from agentmem_ref import AgentMemory, policy
    from agentmem_ref.runtime.restart_runtime import RuntimeRecoveryError
    require(Path(agentmem_ref.__file__).resolve().is_relative_to(root / "reference"), "wrong import origin")
    report = {"revision": REVISION, "python": sys.version, "sqlite": sqlite3.sqlite_version,
              "evidence_class": "exploratory_public_facade_probe", "authority_effect": "none", "cases": []}
    with tempfile.TemporaryDirectory(prefix="agmi-public-erasure-") as tmp:
        for mode in ("logical", "permanent"):
            case = Path(tmp) / mode
            case.mkdir()
            try:
                report["cases"].append(run_case(case, mode, AgentMemory, policy, RuntimeRecoveryError))
            except Exception as exc:
                report["cases"].append({"mode": mode, "snapshot_outcome": "blocked", "detail": f"{type(exc).__name__}: {exc}"})
    require(not git("status", "--porcelain", "--untracked-files=all"), "probe changed runtime checkout")
    print(json.dumps(report, indent=2))
    return int(any(case["snapshot_outcome"] == "blocked" for case in report["cases"]))


if __name__ == "__main__":
    raise SystemExit(main())
